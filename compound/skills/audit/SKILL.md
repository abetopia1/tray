---
name: audit
description: Run an independent audit of the current change before calling it done. Use after finishing any nontrivial change, when the compound audit gate blocks a stop, or when the user asks for a check of work just completed.
argument-hint: "[what to audit, optional]"
---

# Audit

The author of a change is the worst-placed reader to find its faults, because the author reads what they meant. This skill hands the change to a reviewer that starts cold.

Scope for this run, if the user gave one: $ARGUMENTS

## Steps

1. Build the brief. It holds three things and nothing else.
   - The user's request in their own words. Include every message that shaped the ask.
   - The base ref. `python3 "${CLAUDE_SKILL_DIR}/../../scripts/audit_state.py" status` prints it.
   - The claims you intend to make in your final message, one per line.

   Leave out your reasoning and your opinion of the work. A reviewer who is handed the author's reasoning tends to confirm it.

2. Start the `compound:auditor` agent with that brief. If that agent type is missing, start a general-purpose agent and give it the full text of `${CLAUDE_SKILL_DIR}/../../agents/auditor.md` as its instructions.

3. Check each finding yourself before acting on it. The auditor can be wrong. Fix every blocker and major finding that holds up. For a finding you reject, keep one line saying why.

4. After fixes, send the auditor back with the list of findings and ask it to confirm each one is closed. Skip the second pass only when the fixes are a few lines and you ran the proof yourself.

5. Record the verdict. The audit gate reads this stamp.

   ```sh
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/audit_state.py" stamp PASS "one-line summary"
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/audit_state.py" stamp FAIL "what is still open"
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/audit_state.py" stamp WAIVED "why no audit was needed"
   ```

   Stamp after the last edit. Any later edit changes the fingerprint and the stamp stops counting.

6. Tell the user the verdict, what the audit found, what you fixed, what stays open, and what the auditor could not check. Never report a PASS for an audit that did not run.

7. If the audit caught a mistake that could recur, run the retro skill so the next session starts with the lesson.

## When to waive

Waive for a change that cannot be wrong in a way an audit would catch, such as a typo fix or a comment. Give the reason in the stamp and repeat it in your final message. A waiver is a record that you chose to skip, so the user can see how often it happens.
