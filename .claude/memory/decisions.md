# Decisions

Choices that a later session should not reopen without a new reason.

## D-001 Ship the loop as a plugin
- Chose: a plugin in `compound/`, with the marketplace manifest at the repo root
- Over: project-only config under `.claude/`
- Because: a plugin installed at user scope follows the account into every repo and cloud session, and project config works only inside this repo. The repo carries no `.claude/settings.json` that enables the plugin, because a session on a branch where the marketplace manifest is not yet on `tray` could not resolve it
- Date: 2026-12-21

## D-002 Keep two memory stores
- Chose: repo lessons in `.claude/memory/`, loaded through `CLAUDE.md` imports, and personal lessons in Claude's account memory
- Over: one store for both
- Because: this repo is public, and a lesson about one repo is noise in every other
- Date: 2026-12-21

## D-003 The audit gate blocks once per change set
- Chose: one block per fingerprint, a 40-line threshold, and a WAIVED stamp for trivial changes
- Over: blocking until an audit passes
- Because: a gate that can trap a session gets switched off, and a waiver that leaves a record still shows how often audits are skipped
- Date: 2026-12-21

## D-004 Second opinion and fan-out run only when invoked
- Chose: `disable-model-invocation: true` on both skills
- Over: letting the model start them on its own judgement
- Because: one sends code to an outside service and the other spends tokens in a burst, and both are the user's call
- Date: 2026-12-21
