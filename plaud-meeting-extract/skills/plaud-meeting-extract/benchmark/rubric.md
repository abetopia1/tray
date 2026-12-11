# Scoring rubric

This rubric is locked with the regression cases. Changing it changes what a
score means, so a change needs a new lock and a note in the changelog.

## Unit of scoring

A gold unit is one item a correct extraction holds. Units are fixed before any
candidate is scored.

- One deliverable is one unit. Work that can be owned, completed, conditioned
  or timed apart is split into separate units.
- Each part of a multipart question is one unit.
- An inquiry and the thing it seeks are two units.
- Work that is dropped and restored in one meeting is one unit with two
  change events.
- The same meeting uploaded twice yields each unit once.

## Alignment

A record aligns with a gold unit when it has the unit's type and cites at
least one of the unit's anchor turns. Ties go to the record whose text holds
more of the unit's match terms. Alignment is one to one.

| Record | Counts as |
|---|---|
| Aligned with a required unit | A true positive |
| Aligned with an optional unit | Neither for nor against |
| Unaligned, citing only trap turns, with no forbidden value | Tolerated |
| Unaligned otherwise | A false positive |

An optional unit is one a careful reader could include or leave out. The gold
labels of a synthetic case are otherwise exhaustive.

## Metrics

Each rate carries its numerator, denominator and 95% Wilson interval.

| Metric | Numerator over denominator |
|---|---|
| `accepted_commitment_precision` | Records asserting a commitment or an acceptance that align with a gold accepted commitment, over all such records |
| `action_recall_<class>` | Aligned gold actions over gold actions, by commitment class |
| `named_owner_precision` | Named owners that match the gold owner, over named owners |
| `resolvable_owner_coverage` | Gold owners that were recovered, over gold units with a nameable owner |
| `unnecessary_unknowns` | Values left unknown that the gold holds, over such values in aligned records |
| `critical_unresolved_recall` | Critical open units that are present and still open, over critical open units |
| `inventory_critical_recall` | Critical open units cited by an inventory item, over critical open units |
| `false_closure` | Open gold states recorded as settled, over open gold states in aligned records |
| `false_reopening` | Settled gold states recorded as open, over settled gold states in aligned records |
| `final_state_correctness` | Correct state fields over state fields the gold specifies |
| `date_correctness`, `site_correctness`, `quantity_correctness`, `milestone_type_correctness` | Correct items over items the gold specifies |
| `change_event_correctness` | Gold change events found with the right type and target, over gold change events |
| `spurious_changes` | Change events the gold does not hold, over change events |
| `trap_hits` | Traps triggered, over traps |
| `mechanical_citation_validity` | Quotes found in the cited turn, over quotes |
| `semantic_support` | Fields a human reviewer judged supported, over fields reviewed |
| `whole_record_correctness` | Units with every specified field, date, site and link right, over required units |
| `adapter_checks` | Expected adapter and run outcomes observed, over outcomes checked |

A missed unit counts against `whole_record_correctness`. A null owner where
the gold owner is null is correct. A named owner where the gold owner is null
is wrong.

## Semantic support

Code cannot score whether a quote supports a field. A person reads each field
with its quote and writes `true` or `false` in a labels file.

```json
{"<case id>": {"A-001.owner": true, "A-001.acceptance": false}}
```

Pass it with `--labels`. Without it the metric prints as not scored.

## Traps

A trap is a state the transcript invites and does not support. Examples are a
deferral recorded as a commitment, a planning date recorded as confirmed, and
a sentence addressed to the assistant recorded as assigned work.

## Error stages

When a unit is missed or wrong, assign the earliest stage that lost it.

| Stage | Evidence |
|---|---|
| Missing speech | The recording does not contain the words |
| Wrong words | The raw transcript differs from the audio |
| Speaker confusion | The words are attributed to the wrong label |
| Identity mapping | The label is right and the person is wrong |
| Retrieval | A page, range or version is missing. The adapter checks catch this |
| Interpretation | Both passes had the words and misread or missed them |
| Reconciliation | A pass had it right and the final records do not |
| Rendering | The records are right and a deliverable is not |

The scorer assigns interpretation and reconciliation from the pass outputs
and retrieval from the adapter checks. The first four need the audio.

## Annotation of real meetings

- Two people label each consequential meeting without seeing each other's
  labels or any system output.
- A third person adjudicates each disagreement and records the reason.
- `gold.json` names the annotators and the adjudicator.
- Split development and evaluation by meeting or by project sequence, so
  near-duplicate context never sits on both sides.
