# tray

A tray of independent packages. Nothing here shares a build, so a change in one package needs only that package's checks.

| Path | What | Check |
|---|---|---|
| `src/`, `supabase/` | tray-admin, a Next.js 14 admin back office on Supabase | `npm run build`. As of 2026-12-21 it fails on type errors in `src/lib/i18n/context.tsx`, `src/lib/supabase/server.ts` and `src/middleware.ts`. `npm run lint` has no ESLint config and stops at a setup prompt. |
| `hermes-fix/` | Hermes agent efficiency fix, installed on a Mac by `apply.sh` | `hermes-fix/README.md` lists the verify steps |
| `paste_census.py` | Paste clipboard export and dashboard | `python3 paste_census.py --help` |
| `compound/` | Claude Code plugin with the audit, retro, second-opinion and fan-out loop | `python3 -m unittest discover -s compound/tests` |

## Rules

- This repo is public. Keep client names, store data, credentials and personal details out of new files.
- The default branch is `tray`.
- Shell scripts run under `/bin/sh` on macOS. Write POSIX shell and avoid bash 4 features.
- Before reporting a nontrivial change as done, run the audit skill and record its verdict. The skill comes from the `compound` plugin. Without the plugin, follow `compound/skills/audit/SKILL.md` by hand.
- After a correction from the user or an audit FAIL, run the retro skill, or follow `compound/skills/retro/SKILL.md`.

## Memory

@.claude/memory/lessons.md
@.claude/memory/decisions.md
