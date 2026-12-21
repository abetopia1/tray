# Lessons

Rules this repo has already paid for. The auditor runs each one as a check. The retro skill adds, merges and retires entries, and holds the list to 30.

## L-001 Resolve paths from the target home
- When: a tool keeps a separate home per profile, as Hermes does
- Do: read config, env and skills from the target home, and look for the shared install under the root home
- Why: a profile install looked for the interpreter inside the profile, found none and stopped (commits 5e13c58, 9ca951b, 2026-10)
- Seen: 2

## L-002 Reset the keys a switch leaves behind
- When: a script or overlay changes a provider, a mode or a model
- Do: set every key the old value implied, including the ones that must be cleared
- Why: a wire mode left over from the previous provider was applied to the new one (commit 19c0427, 2026-10)
- Seen: 1

## L-003 Describe a setting by what it enforces
- When: documenting or choosing a config key
- Do: check the key against the tool's docs and say whether it warns or stops
- Why: a run budget was documented as a hard stop and turned out to be a wrap-up notice (commit 383ec5a, 2026-10)
- Seen: 1

## L-004 Rollback restores the first backup
- When: writing an apply and rollback pair
- Do: keep the backup taken before the first apply, and restore that one even after a second apply
- Why: rollback restored the latest backup, and after a second apply the latest backup was already the changed state (commit 383ec5a, 2026-10)
- Seen: 1

## L-005 Deliver before the deadline check
- When: a wrapper caps a job's run time
- Do: save and deliver the output first, then test the cutoff
- Why: a time-boxed wrapper marked a complete result as failed because the final save missed the cutoff (commit 4ded06c, 2026-10)
- Seen: 1

## L-006 A source that fails is reported as blocked
- When: one job collects from several sources
- Do: record each failed or timed-out source with its reason, and keep the rest of the output
- Why: an unreadable source read as empty data looks the same as "nothing to report" (commit 4ded06c, `hermes-fix/rules/SOUL-efficiency.md`). The reviewer script repeated it, sending a partial diff with exit 0 when the base ref did not exist (audit of 2026-12-21)
- Seen: 3
- Enforced by: `compound/tests/test_second_opinion.py`, for the reviewer script only

## L-007 Wrap `useSearchParams()` pages in Suspense
- When: a Next.js App Router page calls `useSearchParams()`
- Do: render the component that calls it inside a `<Suspense>` boundary
- Why: the production build failed on two admin pages until the boundary was added (commit f650d23)
- Seen: 1

## L-008 Install lines clone the default branch
- When: a README gives a clone or install command
- Do: clone without `--branch`, so the command follows the default branch, which is `tray` in this repo
- Why: an install line pinned a working branch that stops existing after merge (commit d561614, 2026-10)
- Seen: 1

## L-009 Scan exactly what is sent
- When: a guard inspects data before it leaves the machine
- Do: run the guard on the full text before any cut, then on the final outgoing text, every line of both
- Why: a credential scan read only added lines, so a key on a removed or context line went out. The fix then scanned after truncation, and the head of a key that straddled the cut went out (audit of 2026-12-21, both passes)
- Seen: 2

## L-010 Pin git's output format in scripts
- When: a script parses or forwards `git diff` output
- Do: pass `--no-color --no-ext-diff --no-textconv --no-renames`
- Why: `color.ui=always` and `diff.external` changed the output and defeated a line-prefix check (audit of 2026-12-21)
- Seen: 1

## L-011 Resolve path arguments from the working directory
- When: a script takes paths and runs git from the repo root
- Do: convert each argument to a repo-relative path first, and refuse a path outside the repo
- Why: from a subdirectory, `mod.py` selected the root file and `.` selected the whole repo (audit of 2026-12-21)
- Seen: 1

## L-012 Treat a symlink as a link
- When: a script reads working tree files to send, count or hash
- Do: test `os.path.islink` before opening, and never read through the link
- Why: an untracked link to a file outside the repo had its target's content sent (audit of 2026-12-21)
- Seen: 1

## L-013 Never run git inside a nested repository
- When: a script meets a nested repository or a submodule in the working tree
- Do: keep git's working directory at the session's own repo root, pass `--ignore-submodules=dirty` to diffs, and read nested files directly if their content is needed
- Why: git obeys the nested directory's config, and a `core.fsmonitor` command set there ran during the Stop hook (audit of 2026-12-21, second pass)
- Seen: 1
- Enforced by: `compound/tests/test_audit_state.py`

## L-014 Test a blocking guard against ordinary input
- When: a pattern check can stop a run
- Do: add tests for what must pass as well as what must be caught, using ordinary code such as kebab-case names, ids and encoded blobs
- Why: a credential pattern widened to close gaps then blocked sends on names like `task-1234-Add-user-export-endpoint` (audit of 2026-12-21, third pass)
- Seen: 1
