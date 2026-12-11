# plaud-meeting-extract

A Claude Code plugin that turns Plaud recordings into a draft record of
commitments, decisions and open items. Every field cites a quote in the
pinned transcript. A command-line tool enforces the rules and reports each
check as PASSED, FAILED or NOT RUN.

The output is a draft for a person to review. The plugin sends nothing,
schedules nothing and changes no tracker.

## Layout

| Path | Holds |
|---|---|
| `.claude-plugin/plugin.json` | Plugin manifest |
| `skills/plaud-meeting-extract/SKILL.md` | The workflow Claude follows |
| `skills/plaud-meeting-extract/scripts/mx.py` | Run tool: scope, manifest, pinning, validation, rendering, history |
| `skills/plaud-meeting-extract/scripts/mx_eval.py` | Benchmark tool: scoring, gates, perturbations, lock |
| `skills/plaud-meeting-extract/references/` | Pass prompts, record model, reconciliation, Plaud notes, evaluation |
| `skills/plaud-meeting-extract/profiles/` | Domain profiles: `general` and `fuzzys-toast` |
| `skills/plaud-meeting-extract/schemas/` | JSON schemas for records, inventory, dispositions, context pack |
| `skills/plaud-meeting-extract/benchmark/` | 2 development cases, 24 locked regression cases, rubric, targets |
| `skills/plaud-meeting-extract/tests/` | Unit tests |
| `agents/` | Two restricted agents, one per extraction pass |
| `hooks/` | Guard hook and capture hook |

## Requirements

- Python 3.9 or later. Standard library only.
- The Plaud connector, for live recordings. The tool also accepts a saved
  tool result or a transcript exported from Plaud.

## Install

```
claude --plugin-dir /path/to/plaud-meeting-extract
```

The skill folder also works alone, copied into `~/.claude/skills/`. Without
the plugin the two hooks and the two restricted agents are absent, and the
tool reports the checks that depend on them as NOT RUN.

## How a run goes

1. Bind each recording to one employer and one project, on evidence.
2. Freeze the manifest of sources and read-only tools.
3. Retrieve the transcript and pin an immutable snapshot.
4. Run two passes that never see each other. One lists what is unresolved.
   The other drafts the records.
5. Reconcile. Every inventory item, later mention and lint gets a ruling.
6. Validate. The tool checks quotes, speakers, state rules, dates and links.
7. Render a manager readout and an audit record from the validated records.
8. A person reviews. Only then does the history register change.

`SKILL.md` gives the commands.

## What is enforced, and how

| Kind | Examples |
|---|---|
| By code | Frozen manifest, environment isolation, pinned snapshots, quote and speaker checks, state rules, change-event scope, deterministic rendering, rerun guard |
| By code, then judgment | Support verdicts, later-mention rulings, inventory dispositions, lints |
| Needs a capability | Hook-verified read-only boundary and pass separation, audio review, provider comparison |

`references/improvements-map.md` lists all 60 improvements with the mechanism
behind each one.

## Where data lives

Meeting content never enters this folder. Each environment keeps its context
pack, snapshots, runs, corrections and history under `$MX_HOME`, which
defaults to `~/.plaud-meeting-extract`. Set `MX_HOME` to move it.

## Tests

```
cd skills/plaud-meeting-extract/tests
python3 -m unittest
```

The tests use the development cases and throwaway workspaces.

## Benchmark

```
python3 skills/plaud-meeting-extract/scripts/mx_eval.py selftest
python3 skills/plaud-meeting-extract/scripts/mx_eval.py verify-lock
```

`references/evaluation.md` covers gate runs. `benchmark/README.md` lists the
cases and their limits.

## Limits

- The regression set is synthetic, short and written by the author of the
  prompts. It checks named failure modes. It cannot show the release targets,
  because its denominators are too small.
- No public-corpus cases and no approved real meetings are included.
- Semantic support verdicts are a model's reading until a person labels them.
- The later-mention scan matches shared terms. A reference made only by a
  pronoun is left to the reader.
- Plugin hooks are documented for Claude Code. Their behaviour in other
  surfaces is not documented, so check `<run>/ops_log.jsonl` before you
  declare `tool_guard=hook`.
- Plaud Work Credits are not visible to the tool. It records only the usage
  it is given.

## Versioning and rollback

`bundle.json` versions seven components and `bundle.lock.json` pins their
hashes. Every run records the bundle hash and the model.

```
python3 skills/plaud-meeting-extract/scripts/mx.py bundle verify
```

To roll back, check out the earlier release of this folder. Environment data
is separate and stays as it was.
