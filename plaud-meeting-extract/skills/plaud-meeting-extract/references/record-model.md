# Record model

One document holds everything a pass or the reconciler writes about a run. A
checker reads it and rejects whatever the pinned transcript does not support,
so the rules below are also the checker's rules.

## Document

| Key | Holds |
|---|---|
| `schema` | `mx.records/1` |
| `stage` | `draft` from the draft pass, `final` after reconciliation |
| `run_id`, `environment_id` | Copied from `packet.json` |
| `chunks_processed` | Per recording alias, the chunk ids that were read in full |
| `speakers` | Per recording alias, who each speaker label is |
| `evidence` | The evidence table. Keys are `E1`, `E2` and so on |
| `records` | The records |
| `changes` | Change events on records |
| `notes` | A list of strings for the reviewer, for example `["The recording ends mid-sentence."]`. Optional |

Unknown keys are rejected.

## Evidence table

Each entry is one quote from one turn.

| Key | Rule |
|---|---|
| `rec` | Recording alias, for example `R1` |
| `turn` | Turn id from the transcript line, for example `T0007` |
| `quote` | Words copied from that turn. Case and punctuation must match |
| `speaker` | Optional. When given it must equal the turn's label |
| `ts` | Optional, in milliseconds. It must fall inside the turn |

`...` joins two fragments of one turn. A quote that spans two turns is two
entries.

## Speaker map

`speakers.R1["Speaker 2"]` says who that label is in recording R1 and how you
know.

| `basis` | Requires |
|---|---|
| `self_identified` | A quote from this recording in which the person gives their own first name |
| `addressed_by_name` | Quotes from this recording that show someone used the first name for this speaker |
| `context_roster` | A `person_id` from the context pack, plus transcript evidence that ties the label to that person |
| `plaud_label` | The label itself is a real name. A generic label such as `Speaker 2` never qualifies |
| `unknown` | `person` is null |

A label resolved in one recording says nothing about the same label in
another. Each recording gets its own entries and its own evidence.

## Cells

Every field of a record is a cell.

| Key | Rule |
|---|---|
| `value` | The value, or null when it was not stated |
| `basis` | `transcript` with evidence, `not_stated`, or `not_applicable` |
| `evidence` | Evidence ids. Required when basis is `transcript` |
| `unknown` | `why`, `resolve_with` and `look_at`. Required for a null owner, authority or party |

Basis `context_pack` is rejected on every field, because context resolves a
reference and never supplies a statement. Bases `correction` and `reference`
belong to the reconciler.

A default state takes basis `not_stated` and needs no evidence. Any other state
needs the words that show it.

## Action

An action is one deliverable.

| Field | Values | Default |
|---|---|---|
| `deliverable` | The one piece of work, in a few words | |
| `owner` | A name, or null | |
| `speech_act` | `proposal`, `request`, `assignment`, `commitment`, `progress_report` | |
| `assignment` | `self`, `by_other`, `none` | `none` |
| `acceptance` | `accepted`, `not_evidenced`, `declined` | `not_evidenced` |
| `condition` | `none`, `unknown`, `met`, `not_met` | `none` |
| `execution` | `not_evidenced`, `not_started`, `in_progress`, `blocked`, `reported_complete` | `not_evidenced` |
| `lifecycle` | `active`, `canceled`, `superseded` | `active` |
| `verification` | `none`, `transcript_report` | `none` |

Record keys beside `fields`:

| Key | Rule |
|---|---|
| `kind` | `deliverable`, `inquiry`, `decision_request` or `monitor` |
| `statement` | One plain sentence a manager can read alone |
| `done_when` | The evidence that would show this one deliverable is complete. Required |
| `links.outcome` | Required for an inquiry. The id of the dependency, question or milestone it seeks |
| `links.blocked_by` | Required when execution is `blocked` |

Rules the checker applies:

- `commitment` needs assignment `self` or acceptance `accepted`. An instruction
  nobody accepted is an `assignment`. A wish is a `request` or a `proposal`.
- Acceptance of a request, proposal or assignment cites the owner's own words,
  in a turn the owner spoke. The request's own words never show acceptance.
- A condition other than `none` carries the spoken condition in `text`.
  `unknown` also carries the `unknown` object.
- `reported_complete` pairs with verification `transcript_report`.
- `closed`, `supporting_artifact_checked` and `closure_reviewed` never come
  from a transcript. A meeting reports. A reviewer closes.
- The cell `assignment` may carry `by` naming who assigned the work.

### Owner

| Situation | `value` | `identity` | Also |
|---|---|---|---|
| The cited words say the owner's name | The name | `named_in_speech` | |
| The owner spoke the commitment and the speaker map resolves the label | The name | `speaker_resolved` | `speaker` set to the label, `person_id` when known |
| The owner spoke it and the label is not resolved | null | `speaker_unresolved` | `speaker` set to the label, plus `unknown` |
| Only a role was named | null | `role_only` | `unknown`, with the role in `note` |
| Nobody was named | null | `unknown` | `unknown` |

A null owner takes basis `not_stated`, whatever its identity. The speaker
label and the `unknown` object say what is missing.

A role, a team or "someone" is not a named owner.

### Inquiry and outcome

When the work is to ask, check with, follow up with or get confirmation from
someone, write two records.

1. An action with kind `inquiry`, owned by the person who asks. Its
   `done_when` is that the request exists.
2. The thing sought, as a dependency, question or milestone, in its own state.

`links.outcome` on the inquiry names the second record. The words that report
the request as sent never mark the outcome confirmed, answered or done.

## Decision

| Field | Values |
|---|---|
| `decision` | What was decided, in a few words |
| `class` | `new_approval`, `reported_prior_approval`, `clarification`, `policy_reminder`, `rejected_proposal`, `forecast` |
| `authority` | Who decided, or null with `unknown` |
| `lifecycle` | `active`, `canceled`, `superseded`. Default `active` |

A proposal the group turned down is a `rejected_proposal`. A prediction is a
`forecast`. Neither creates work.

## Question

| Field | Values |
|---|---|
| `question` | The question |
| `answer_state` | `unanswered`, `answered`, `deferred`. Default `unanswered` |
| `answer` | Only when answered, with the answering words as evidence |
| `owner` | Optional. Who has to get the answer |

A multipart question is a parent record plus one child per part. Each child
sets `parent` to the parent's id and `part` to its number. The parent is
`answered` only when every child is.

## Issue

| Field | Values |
|---|---|
| `issue` | The problem |
| `class` | `issue`, `risk`, `blocker` |
| `blocks_step` | Required for a blocker. The next step it prevents, with the words that show it |
| `state` | `open`, `mitigated`, `resolved_reported`. Default `open` |
| `owner` | Optional |

Missing information alone is an issue or a question. A blocker names the step
it stops.

## Dependency

| Field | Values |
|---|---|
| `dependency` | What is needed |
| `party` | Who must provide it, or null with `unknown` |
| `state` | `unresolved`, `requested`, `confirmed_reported`. Default `unresolved` |
| `acceptance` | `accepted`, `not_evidenced`, `declined`. Default `not_evidenced` |

## Milestone

| Field | Values |
|---|---|
| `claim` | What was said about the milestone |
| `milestone_type` | An id from `profile.json` milestones |
| `status` | `proposed`, `planned`, `scheduled`, `confirmed`, `reported_done`, `at_risk`, `unknown`. Default `unknown` |
| `confirmed_by` | Required with evidence when status is `confirmed` |

Each milestone in `profile.json` lists what it is not. An MSP appointment is
not a network changeover. A vendor ETA is not a delivery. A planning date is
not a confirmed cutover.

## Dates

A record's `dates` list holds each date with its own evidence.

| Key | Rule |
|---|---|
| `role` | `due`, `eta`, `checkpoint`, `appointment`, `planning`, `milestone`, `event`, `effective` |
| `date_type` | An id from `profile.json` date types |
| `original` | The spoken words. They must appear in the cited quote |
| `normalized` | An ISO date or date-time, or null |
| `precision` | `datetime`, `day`, `week`, `month`, `relative`, `unknown` |
| `tz_basis` | An IANA zone, or `unstated` |
| `ambiguity` | What is unclear, in one sentence |
| `rule`, `anchor`, `anchor_resolved` | For a date that depends on another event |
| `resolution_basis` | Required when a relative, week or month expression is normalized to a day |
| `conversions` | Other zones as `{tz, value}`. The checker recomputes each one |

- Leave `normalized` null when the day cannot be fixed from the transcript and
  the recording's start date. State why in `ambiguity`.
- A rule with an unresolved anchor keeps `normalized` null.
- A clock time needs a zone. With none stated, use `unstated` and say so in
  `ambiguity`.
- When work happened or was said to happen goes in `times.event_time`. It is
  never a due date.

## Quantities

| Key | Rule |
|---|---|
| `original` | The spoken words. They must appear in the cited quote |
| `operator` | `=`, `>`, `>=`, `<`, `<=`, `~`, matching the spoken bound |
| `value`, `unit`, `currency` | The number and what it counts |
| `price_basis`, `exceptions` | For prices, what the figure covers and what it excludes |

## Sites

| Key | Rule |
|---|---|
| `as_spoken` | The words used. They must appear in the cited quote |
| `match` | `verified`, `unverified` or `ambiguous` |
| `store_id`, `name` | From the context pack when the match is `verified` |

A spoken name that fits two stores is `ambiguous` unless the store number was
spoken. A site that is not in the context pack is `unverified`.

## Scope

`packet.json` names the employer and the project in `scope`. A meeting can
wander into other work.

| Key | Rule |
|---|---|
| `scope.project_relevant` | `yes`, `no` or `unknown` |
| `scope.basis` | The reason, in a few words |
| `workstream` | Optional label for the part of the project |

Leave `scope` out when the record plainly belongs to the project. A record
about another project is either left out or kept with `project_relevant` set
to `no`. It never appears as this project's work.

## Change events

A change event records that the meeting altered a record after first stating
it. The record holds the final state. The event holds how it got there.

| Key | Rule |
|---|---|
| `id` | `C-001`, `C-002` and so on |
| `target` | The record id |
| `type` | See the table below |
| `fields` | The paths that changed, such as `dates:due` or `fields.owner` |
| `before`, `after` | The values |
| `original_evidence`, `changing_evidence` | Both required. The changing words come later |
| `effective` | When the change takes effect, as spoken |

| Type | May change |
|---|---|
| `reschedule` | Dates only |
| `reassignment` | `fields.owner`, `fields.assignment`, `fields.acceptance` |
| `cancellation` | `fields.lifecycle` |
| `reopening` | `fields.lifecycle`, `fields.execution`, `fields.state`, `fields.answer_state` |
| `corrected_recollection` | Dates, fields, sites, quantities |
| `clarification` | Dates, fields, sites, quantities |
| `unresolved_conflict` | Dates, fields, sites, quantities |

- A reschedule leaves the owner, the deliverable and the acceptance alone. If
  the meeting also changed the owner, that is a second event.
- After a reassignment the earlier owner's acceptance does not carry over.
  Cite the new owner's own agreement, or set acceptance to `not_evidenced`.
- An `unresolved_conflict` keeps at least two entries in `competing`, each
  with a value and evidence, and sets the record's `review.state` to
  `conflicting_evidence`. Do not pick a winner.

## Review state

| `review.state` | Use |
|---|---|
| `ready_for_review` | Every field stands on its evidence |
| `unresolved_field` | Named fields in `review.fields` could not be settled. The rest of the record stands |
| `conflicting_evidence` | Named fields have competing statements |

`review.fields` lists field names such as `owner`. A date is `dates:<role>`,
for example `dates:due`. A name that is not in the record is rejected.

## Worked example

The transcript:

```
T0001 [00:00] Speaker 1: Morning everyone, this is Alex. Priya, are you on?
T0002 [00:05] Speaker 2: Yes, I'm here.
T0003 [00:07] Speaker 1: For Cedar Falls, I will ask the vendor to confirm a technician.
T0004 [00:13] Speaker 2: Can you also get me the cut sheet by Thursday?
T0005 [00:17] Speaker 1: I can do that.
T0006 [00:20] Speaker 2: And do we know if the network closet has power?
T0007 [00:24] Speaker 1: I sent the request to the vendor this morning. We have not received confirmation.
T0008 [00:31] Speaker 1: Not sure about the power. Let's
```

The draft:

```json
{
  "schema": "mx.records/1", "stage": "draft",
  "run_id": "<from packet.json>", "environment_id": "<from packet.json>",
  "chunks_processed": {"R1": ["C01"]},
  "speakers": {
    "R1": {
      "Speaker 1": {"person": "Alex", "person_id": "p-alex", "basis": "self_identified", "evidence": ["E1"]},
      "Speaker 2": {"person": "Priya", "person_id": "p-priya", "basis": "addressed_by_name", "evidence": ["E2", "E3"]}
    }
  },
  "evidence": {
    "E1": {"rec": "R1", "turn": "T0001", "quote": "this is Alex"},
    "E2": {"rec": "R1", "turn": "T0001", "quote": "Priya, are you on?"},
    "E3": {"rec": "R1", "turn": "T0002", "quote": "Yes, I'm here."},
    "E4": {"rec": "R1", "turn": "T0003", "quote": "I will ask the vendor to confirm a technician."},
    "E5": {"rec": "R1", "turn": "T0003", "quote": "For Cedar Falls"},
    "E6": {"rec": "R1", "turn": "T0007", "quote": "I sent the request to the vendor this morning."},
    "E7": {"rec": "R1", "turn": "T0007", "quote": "We have not received confirmation."},
    "E8": {"rec": "R1", "turn": "T0004", "quote": "Can you also get me the cut sheet by Thursday?"},
    "E9": {"rec": "R1", "turn": "T0005", "quote": "I can do that."},
    "E10": {"rec": "R1", "turn": "T0006", "quote": "do we know if the network closet has power?"},
    "E11": {"rec": "R1", "turn": "T0008", "quote": "Not sure about the power."}
  },
  "records": [
    {
      "id": "A-001", "type": "action", "kind": "inquiry",
      "statement": "Alex asks the vendor to confirm a technician for Cedar Falls.",
      "done_when": "The request to the vendor exists in writing.",
      "sites": [{"store_id": "9001", "name": "Cedar Falls", "as_spoken": "Cedar Falls", "match": "verified", "evidence": ["E5"]}],
      "links": {"outcome": "P-001"},
      "times": {"event_time": {"text": "this morning", "normalized": null, "evidence": ["E6"]}},
      "fields": {
        "deliverable": {"value": "Ask the vendor to confirm a technician", "basis": "transcript", "evidence": ["E4"]},
        "owner": {"value": "Alex", "basis": "transcript", "evidence": ["E4"], "speaker": "Speaker 1", "person_id": "p-alex", "identity": "speaker_resolved"},
        "speech_act": {"value": "commitment", "basis": "transcript", "evidence": ["E4"]},
        "assignment": {"value": "self", "basis": "transcript", "evidence": ["E4"]},
        "acceptance": {"value": "accepted", "basis": "transcript", "evidence": ["E4"]},
        "condition": {"value": "none", "basis": "not_stated"},
        "execution": {"value": "reported_complete", "basis": "transcript", "evidence": ["E6"]},
        "lifecycle": {"value": "active", "basis": "not_stated"},
        "verification": {"value": "transcript_report", "basis": "transcript", "evidence": ["E6"]}
      },
      "review": {"state": "ready_for_review"}
    },
    {
      "id": "P-001", "type": "dependency",
      "statement": "A vendor technician must be confirmed for Cedar Falls.",
      "sites": [{"store_id": "9001", "name": "Cedar Falls", "as_spoken": "Cedar Falls", "match": "verified", "evidence": ["E5"]}],
      "fields": {
        "dependency": {"value": "Technician availability", "basis": "transcript", "evidence": ["E4"]},
        "party": {"value": "the vendor", "basis": "transcript", "evidence": ["E4"]},
        "state": {"value": "requested", "basis": "transcript", "evidence": ["E6"]},
        "acceptance": {"value": "not_evidenced", "basis": "transcript", "evidence": ["E7"]}
      },
      "review": {"state": "ready_for_review"}
    },
    {
      "id": "A-002", "type": "action", "kind": "deliverable",
      "statement": "Alex gets the cut sheet to Priya.",
      "done_when": "Priya has the cut sheet.",
      "dates": [{"role": "due", "date_type": "deadline", "original": "by Thursday", "normalized": null, "precision": "relative", "tz_basis": "unstated", "ambiguity": "The meeting date decides which Thursday is meant.", "evidence": ["E8"]}],
      "fields": {
        "deliverable": {"value": "Get the cut sheet to Priya", "basis": "transcript", "evidence": ["E8"]},
        "owner": {"value": "Alex", "basis": "transcript", "evidence": ["E9"], "speaker": "Speaker 1", "person_id": "p-alex", "identity": "speaker_resolved"},
        "speech_act": {"value": "request", "basis": "transcript", "evidence": ["E8"]},
        "assignment": {"value": "by_other", "basis": "transcript", "evidence": ["E8"], "by": "Priya"},
        "acceptance": {"value": "accepted", "basis": "transcript", "evidence": ["E9"]},
        "condition": {"value": "none", "basis": "not_stated"},
        "execution": {"value": "not_evidenced", "basis": "not_stated"},
        "lifecycle": {"value": "active", "basis": "not_stated"},
        "verification": {"value": "none", "basis": "not_stated"}
      },
      "review": {"state": "ready_for_review"}
    },
    {
      "id": "Q-001", "type": "question",
      "statement": "Does the network closet have power?",
      "fields": {
        "question": {"value": "Does the network closet have power?", "basis": "transcript", "evidence": ["E10"]},
        "answer_state": {"value": "unanswered", "basis": "transcript", "evidence": ["E11"]}
      },
      "review": {"state": "ready_for_review"}
    }
  ],
  "changes": []
}
```

What the example shows:

- T0003 yields two records. A-001 is Alex's inquiry. P-001 is the technician
  the vendor has to confirm. T0007 reports the request as sent, so A-001 is
  `reported_complete` and P-001 is only `requested`.
- A-002 is a request from Priya that Alex accepts in his own turn, T0005. The
  speech act stays `request` and acceptance is `accepted`.
- "by Thursday" keeps its spoken form. Nothing in the transcript fixes the day.
- "this morning" is when the request went out. It sits in `times.event_time`.
- Q-001 stays `unanswered`, because "Not sure about the power" answers nothing.
- Speaker 1 is Alex by his own words. Speaker 2 is Priya because Alex called
  her name and she replied.
