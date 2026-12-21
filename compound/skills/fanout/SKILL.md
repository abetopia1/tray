---
name: fanout
description: Split a large task into independent slices, build them in parallel subagents, verify each, integrate, and audit the whole. Spends tokens in a burst, so it runs only when the user invokes it.
disable-model-invocation: true
argument-hint: "<task>"
---

# Fan out

Parallel agents help when the slices are independent. They hurt when slices need each other's output, because each agent then guesses at work it cannot see.

Task: $ARGUMENTS

## 1. Decide whether to split

Ask one question of the task. Could two people build these slices at the same time without reading each other's work?

- If no, do the task in this context and tell the user why you did not fan out.
- If only part of it splits, fan out that part and keep the rest here.

## 2. Write the slice table

Show this table to the user before dispatching.

| Slice | Owns | Interface it must honour | Done when |
|---|---|---|---|
| name | files or directories only this slice may write | signatures, schemas or formats shared with other slices | a command whose output proves it |

Rules for the table:

- No path appears under two slices.
- Fix every shared interface in the table. Agents cannot negotiate one mid-flight.
- "Done when" is a command. "Looks right" does not qualify.
- Keep to five slices or fewer. A sixth usually means two slices are too small.

## 3. Dispatch

Start every independent slice in one message so they run together. Use the Agent tool, with `isolation: worktree` for code so slices cannot overwrite each other.

Each brief stands alone, because the agent sees nothing else. It states:

- the goal of the whole task in one sentence, then this slice's part
- the paths the slice owns, and that everything else is read-only
- the interface, copied from the table
- the done-when command
- where the repo's lessons live (`.claude/memory/lessons.md`), with an instruction to read them first
- what to return: the diff summary, the output of the done-when command, and anything it could not finish

Give mechanical slices a cheaper model. Keep slices that need judgement on this session's model.

For more than five slices, or for work with ordered stages, write a Workflow script. The user's invocation of this skill is their opt-in. Stay inside the session's workflow size guideline.

## 4. Verify each return

Run every done-when command yourself. An agent's summary reports what it meant to do. Read the diff of any slice whose command fails or whose summary mentions a workaround.

Send a failed slice back to the same agent with the failing output. Start a fresh agent only when the first one has gone wrong twice.

## 5. Integrate

Merge the slices, then run the full test suite and build. Interface mismatches surface here, so fix them in this context where both sides are visible.

## 6. Audit and retro

Run the audit skill on the integrated change. One audit of the whole catches what per-slice checks cannot, which is how the slices fit. Then run the retro skill if the run taught anything about how to slice this repo.

## 7. Report

Tell the user how many agents ran, which slices passed first time, which needed a second pass, and the audit verdict.
