# Reconciliation

Read this after `reconcile-prepare`. You now hold both passes, the pinned
transcript and the checker. Your job is to settle every difference between the
passes and to judge whether each field's evidence supports it. The checker
proves that a quote exists. Only a reader can say what it supports.

## Files in `<run>/reconcile/`

| File | Who writes it | Holds |
|---|---|---|
| `candidates.json` | Code | Links between inventory items and draft records that cite the same turns |
| `records.json` | You | The final records, seeded from the draft |
| `dispositions.json` | You | One ruling per inventory item, removed record, later mention and lint |
| `review_items.json` | Code | Later-mention candidates and lints from the last `validate final` |

Read `references/record-model.md` before editing `records.json`.

`reconcile-prepare` records a hash of each pass in `candidates.json`. If a
pass file changes afterwards, `validate final` fails with `PASS_CHANGED`.
Carry the change into `records.json`, then run `reconcile-prepare` again. It
never overwrites `records.json` or `dispositions.json`.

A string in the document's `notes` list reaches the audit record and the
evidence record as free text. A `review.note` on a record held as
`unresolved_field` reaches the review queue.

## Order of work

1. Rule on every inventory item.
2. Add what the draft missed. Remove what the transcript does not support.
3. Add a support verdict to every field and date that cites evidence.
4. Run `validate final`. It lists later mentions and lints.
5. Rule on each later mention and each lint.
6. Repeat step 4 until the result is PASS.

## 1. Inventory dispositions

Each inventory item gets exactly one row in `dispositions.inventory`.

| Disposition | Use when | Also give |
|---|---|---|
| `already_represented` | A draft record holds this item in an open state | `records` |
| `added` | You wrote a new final record for it | `records` |
| `resolved_later` | Later words in the meeting settled it | `evidence` ids from the final table, later than the item's turns |
| `duplicate` | It repeats another inventory item | `duplicate_of` |
| `out_of_scope` | It belongs to another project or employer | |
| `insufficient_support` | The cited words do not show an open item | |

Every row carries a `note` saying why. A candidate link in `candidates.json`
means two items cite the same turn. Read both before you call them the same
item, because neighbors share turns.

`already_represented` fails the purpose of the inventory when the draft record
closes what the inventory says is open. In that case the draft record is
wrong. Fix its state, then use `already_represented`.

## 2. Added and removed records

- New ids continue the draft's numbering. Never reuse an id.
- A draft record you drop goes in `dispositions.removed` with a reason of
  `duplicate`, `unsupported`, `out_of_scope`, `merged_into` or `split_into`.
  The last two name the surviving records in `records`.
- Split a compound record when its parts can be owned, completed, conditioned
  or timed apart.

## 3. Support verdicts

Every cell and date with evidence gets `support`. It sits inside the cell or
the date, beside `evidence`.

```json
"owner": {"value": "Sam", "basis": "transcript", "evidence": ["E4"],
          "support": {"verdict": "partial", "risk": "none",
                      "note": "The speaker says we and names nobody."}}
```

| `verdict` | Meaning | Consequence |
|---|---|---|
| `supports` | The quoted words state this value | None |
| `partial` | The words point toward the value and leave part of it open | Set `review.state` to `unresolved_field` and list the field |
| `unsupported` | The words do not state it | Fix the field or remove the claim. The checker rejects the record |

`risk` names the trap you checked for. Any risk other than `none` needs a
`note` saying why the field still stands.

| `risk` | The quote is |
|---|---|
| `rejected_proposal` | A proposal the group turned down |
| `speculation` | A guess or a hope |
| `other_entity` | About another site, vendor or person |
| `negated` | A denial of the state it is cited for |
| `hypothetical` | An if-then that has not happened |
| `question` | A question, which asserts nothing |
| `third_party_report` | Someone relaying what another party said |

Judge each field against its own quote. Do not let a strong quote for the
deliverable carry the owner, the date and the acceptance.

## 4. Final-state review

`validate final` searches the turns after each record's evidence for words
that share its terms. It does this for every record type. Each hit is a
candidate in `review_items.json` with an id such as `LM:A-002:R1:T0041`.

A site or owner named by most records cannot single one record out. Such a
name makes a candidate only beside another shared term, a date word or a
correction word such as "actually" or "moved". The search finds shared words
and nothing else, so read the turns after each record yourself as well.

Rule on each one in `dispositions.later_mentions`. The four lists in
`dispositions.json` have these row shapes.

```json
{
  "inventory": [{"id": "U-001", "disposition": "already_represented", "records": ["A-002"], "note": "Held open as a request."}],
  "removed": [{"id": "A-007", "reason": "merged_into", "records": ["A-003"], "note": "Same deliverable."}],
  "later_mentions": [{"id": "LM:A-002:R1:T0041", "verdict": "no_change", "note": "Repeats the topic."}],
  "lints": [{"id": "LINT:HEDGED:A-004:execution", "verdict": "stands", "note": "The hedge is about timing."}]
}
```

Copy each `id` from `review_items.json`.

| `verdict` | Meaning |
|---|---|
| `no_change` | The later turn touches the topic and changes nothing |
| `restatement` | It repeats the earlier statement |
| `unrelated` | It only shares words |
| `change` | It changes the record. Name the change event in `change` |

A `change` verdict needs a change event in `records.json` whose target is that
record. Pick the event type by what moved. A new date is a `reschedule`. A new
owner is a `reassignment`. "Actually it was the 14th" is a
`corrected_recollection`. Two people disagreeing with neither giving way is an
`unresolved_conflict`, and you keep both values.

## 5. Lints

A lint marks a quote that often fails to support its field. Rule on each in
`dispositions.lints`.

| Lint | Fires when |
|---|---|
| `HEDGED` | A commitment, confirmation or decision rests on hedged words |
| `NEGATED` | The evidence for a firm state contains a negation |
| `QUESTION` | The evidence for a firm state is a question |
| `OTHER_SITE` | The evidence names a site that is not in the record |
| `INQUIRY_KIND` | A deliverable reads as asking and the record is not an inquiry |
| `COMPOUND` | A deliverable holds more than one piece of work |
| `BLANKET_CITATION` | One quote is cited for many unrelated fields |

| `verdict` | Use when |
|---|---|
| `fixed` | You changed the record and the lint no longer fires |
| `stands` | The field is right as written. Say why in `note`. The reviewer sees this |
| `not_applicable` | The pattern matched by accident |

## Holds

A question only the user can answer becomes a hold on one field.

```
mx.py hold add --run <run> --record A-004 --field owner --question "Who is Speaker 3 in the Tuesday call?" --why "Speaker 3 accepted the work and is not on the roster"
```

Hold the field and finish the rest. Set the record's `review.state` to
`unresolved_field` and list the field. Never stop the run for one unknown.

## Corrections from earlier runs

`mx.py corrections apply --run <run>` carries a reviewed correction into this
run when the corrected passage is unchanged. It reports a correction as
`challenged` when the cited text changed and as `orphaned` when no record
cites the passage. Never reapply a challenged correction by hand.

## Current-source checks

Run these only for a source the frozen manifest authorizes.

```
mx.py source-check --run <run> --record M-002 --field status --source "<label>" --tool <tool> --value "<what it says>" --as-of <ISO time> --agrees no --authority-field <profile field>
```

A check never overwrites what the meeting said. Both values stay in the
record with their times, and a disagreement goes to the review queue.

## What the final check enforces

- Every citation resolves to a pinned turn and its quote matches.
- Every record follows the state rules in the record model.
- Every inventory item has one disposition.
- Every draft record survives or has a removal reason.
- Every later mention and every lint has a ruling.
- Every field with evidence has a support verdict, and none is `unsupported`.
