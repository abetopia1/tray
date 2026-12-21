---
name: retro
description: Turn this session's corrections, audit findings and dead ends into lessons that later sessions load. Use at the end of a working session, right after the user corrects an approach, after an audit FAIL, or when the user says "retro", "log that" or "remember this mistake".
argument-hint: "[a specific lesson to log, optional]"
---

# Retro

A lesson that lives only in this conversation is lost when the session ends. This skill writes it where the next session will read it, and where the auditor will check for it.

If the user named a lesson, log that one: $ARGUMENTS

## 1. Collect

Go through the session and list candidates from four sources.

- Corrections from the user. Keep their words.
- Audit and second-opinion findings that held up.
- Approaches that failed and cost real time.
- Approaches the user confirmed as right, when the choice was not obvious.

## 2. Filter

Keep a candidate only when it passes both tests.

- Applicable. A future session would act differently because of it.
- Durable. It holds beyond this task.

Drop status, summaries of finished work, and anything the code or git history already records. Zero lessons is a valid result. Say so and stop.

## 3. Route

| The lesson is about | It goes to |
|---|---|
| How the user wants work done, in any repo | Account memory, as a `feedback` note, through the memory tools if this session has them |
| This repo's code, tools or pitfalls | `.claude/memory/lessons.md` |
| A choice between options, with its reason | `.claude/memory/decisions.md` |

The memory tools carry their own rules on what may be saved. Those rules win. If the session has no memory tools, tell the user which lessons were not saved for that reason.

Repo files are readable by everyone who can read the repo. Keep names, client details and personal facts out of them. Check whether the repo is public before writing, and when in doubt write the lesson in general terms.

## 4. Write

Search the file for a lesson that already covers the case. If one exists, raise its `Seen` count and sharpen its wording. Add a new block only when none fits.

```markdown
## L-012 Resolve paths from the target home
- When: a tool keeps a separate home per profile
- Do: read config, env and skills from the target home, and look for the shared install under the root home
- Why: a profile install found no interpreter and stopped (commit 9ca951b, 2026-10)
- Seen: 1
```

Decisions use the same file style.

```markdown
## D-004 Ship the loop as a plugin
- Chose: a plugin with a marketplace manifest at the repo root
- Over: project-only config under .claude/
- Because: a user-scope plugin follows the account into every repo and cloud session
- Date: 2026-12-21
```

Number each entry one above the highest number in the file. Write `Do` as an instruction that can be checked against a diff, because the auditor runs every lesson as a check.

## 5. Promote

A prose rule gets skipped under pressure. A check does not. When a lesson reaches `Seen: 3`, or when a machine could verify it today, propose the check to the user. A check can be a test, a lint rule, a hook or an assertion in a script. Build it if they agree, then add `- Enforced by: <path>` to the lesson.

## 6. Prune

Every line in these files loads into every session, so each one costs context.

- Hold `lessons.md` to 30 active lessons.
- Merge lessons that overlap.
- Move a lesson to a `## Retired` list at the bottom, one line each, once a check enforces it or its reason no longer holds.

## 7. Wire

The files load only if `CLAUDE.md` imports them. If the repo's `CLAUDE.md` lacks these lines, add them under a `## Memory` heading. Create `CLAUDE.md` if the repo has none.

```markdown
@.claude/memory/lessons.md
@.claude/memory/decisions.md
```

## 8. Report

Give the user a short table with one row per lesson and where it went. Name anything you dropped that they might have expected to see, with the reason.
