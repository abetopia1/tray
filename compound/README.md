# compound

A Claude Code plugin that makes each session leave the next one better off. It adds an independent audit before work is called done, a retro that writes lessons where later sessions load them, a second opinion from an OpenAI model, and a fan-out routine for parallel agents.

## The loop

```
work -> audit -> fix -> retro -> lessons.md -> next session loads the lessons
          ^                           |
          +---- auditor checks -------+
```

1. Claude finishes a change.
2. The Stop hook sees a change set with no passing audit and blocks the stop once.
3. The auditor agent reviews the change cold and returns PASS or FAIL.
4. Claude fixes the findings and stamps the verdict.
5. The retro skill logs each mistake that could recur.
6. `CLAUDE.md` imports the lessons, so the next session starts with them, and the auditor runs each one as a check.
7. A lesson seen three times becomes a test, a lint rule or a hook.

## Parts

| Part | Type | Starts when | Does |
|---|---|---|---|
| `auditor` | agent | Claude or the audit skill calls it | reviews a change against the request, the lessons and the evidence; never edits |
| `audit` | skill | Claude finishes nontrivial work, or `/compound:audit` | briefs the auditor, checks its findings, stamps the verdict |
| `retro` | skill | a correction, an audit FAIL, or `/compound:retro` | writes lessons and decisions, merges duplicates, retires stale ones |
| `second-opinion` | skill | `/compound:second-opinion` only | sends the diff to an OpenAI model and reports its review |
| `fanout` | skill | `/compound:fanout <task>` only | splits a task into slices, runs parallel agents, verifies, integrates, audits |
| audit gate | Stop hook | every stop | blocks once when 40 or more changed lines have no passing audit |

## Install

```sh
claude plugin marketplace add abetopia1/tray
claude plugin install compound@tray
```

Inside a session the same two steps are `/plugin marketplace add abetopia1/tray` and `/plugin install compound@tray`. A user-scope install applies in every repo.

The marketplace reads the default branch, so the install works once this package is merged into `tray`.

## Memory

| Store | Holds | Loaded by |
|---|---|---|
| `.claude/memory/lessons.md` | rules this repo has paid for | the `CLAUDE.md` import, and the auditor |
| `.claude/memory/decisions.md` | choices and their reasons | the `CLAUDE.md` import |
| Claude account memory | how you want work done, in any repo | Claude Code, at session start |

The retro skill adds the import lines to a repo's `CLAUDE.md` the first time it runs there.

## Audit gate

The gate measures the change set, which is every tracked and untracked change between the base ref and the working tree.

| Situation | Result |
|---|---|
| fewer than 40 changed lines | stop allowed |
| change set stamped PASS or WAIVED | stop allowed |
| no stamp, or the files changed after the stamp | blocked once, with the commands to run |
| stamped FAIL | blocked once, with a prompt to fix or disclose |
| a change set the gate has blocked before | stop allowed |
| the hook input carries `stop_hook_active` | stop allowed |
| not a git repo, or the gate hits an error | stop allowed |

The stamp hashes working tree content and the executable bit, so an audit done before a commit still counts after it. Edits under `.claude/memory/` do not move the fingerprint.

The gate never runs git inside a nested repository or a submodule, because git executes commands that such a directory's own config names. An untracked nested repository counts as one line, and edits inside it do not move the fingerprint. A submodule moves the fingerprint only when its commit pointer changes. Adding a nested repository to the index also moves it.

The base ref is the merge base with the default branch. The gate reads `COMPOUND_BASE`, then `CLAUDE_CODE_BASE_REF`, then `origin/HEAD`, `origin/main` and `origin/master`. When none resolves it falls back to `HEAD`, which limits the change set to uncommitted work.

| Variable | Default | Effect |
|---|---|---|
| `COMPOUND_GATE` | on | `off` disables the gate |
| `COMPOUND_GATE_MIN_LINES` | 40 | smallest change set the gate acts on |
| `COMPOUND_BASE` | unset | base branch or commit |

Stamps live in `.git/compound/`, with a running log in `audit-log.jsonl`. Nothing there is committed.

```sh
python3 compound/scripts/audit_state.py status
python3 compound/scripts/audit_state.py stamp PASS "summary"
```

## Second opinion

```sh
python3 compound/scripts/second_opinion.py --dry-run
python3 compound/scripts/second_opinion.py --request "what was asked" --focus "error handling"
```

| Sent | Held back |
|---|---|
| the diff against the base ref | files named like secret stores (`.env`, `*.pem`, `*.key`, `credentials*`) |
| new untracked text files | binary files, symlinks, nested repositories |
| the request and focus text | repo name, remote, branch, author |
| | everything under `.claude/memory/` |

The script scans the full outgoing text, which covers added, removed and context lines plus the request. One match against a credential pattern stops the send, and the script exits with code 4. The patterns catch common key formats and cannot catch every secret, so read the dry-run file list first.

Path arguments limit the review. They resolve from the working directory, and a path outside the repo is refused.

| Variable | Default |
|---|---|
| `SECOND_OPINION_MODEL` | `gpt-6.3-astra` |
| `OPENAI_API_KEY` | unset; a cloud session's proxy supplies the credential |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` |

## Tests

```sh
python3 -m unittest discover -s compound/tests
claude plugin validate compound
```

The tests use throwaway git repos and a local stand-in for the OpenAI API. They need Python 3.8 or later and git.

## Limits

- The gate is a prompt to audit. Claude writes the stamp, so the gate records a verdict and cannot prove one.
- The second opinion needs credits on the OpenAI account. It has run against the stand-in server only.
- The fan-out skill is a written procedure. It has not been run.
- Nothing triggers the retro skill mechanically. Claude starts it from its description, or the user invokes it.
- A Stop hook runs in the main session. Subagents are not gated.
- The plugin has no scheduled jobs, so nothing runs between sessions. It does not drive the computer or a browser.
