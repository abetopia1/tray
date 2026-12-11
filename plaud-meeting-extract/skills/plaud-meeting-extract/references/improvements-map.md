# Improvements map

Each of the 60 improvements, the mechanism that carries it, and how it is
enforced.

| Enforcement | Meaning |
|---|---|
| Code | `mx.py` or `mx_eval.py` refuses or fails the run when the rule is broken |
| Code, then judgment | Code forces a ruling to exist. A model or a person makes the ruling |
| Capability | Works only where the session has the named capability. Otherwise the check reports NOT RUN |
| Process | A documented procedure a person follows |

## Scope and isolation

| # | Improvement | Mechanism | Enforcement |
|---|---|---|---|
| 1 | Bind every recording | `bind` stores employer, project, account, output destination and the evidence. `manifest add-source` refuses an unbound recording | Code |
| 2 | Eligibility apart from relevance | `bind --eligible` and `--relevant` are separate. Each record can carry `scope.project_relevant` | Code for the binding. Judgment per record |
| 3 | Frozen manifest | `manifest freeze`. `ingest` and `pin` refuse anything outside it. `manifest amend` needs the user's quoted approval | Code. The guard hook also denies the Plaud call |
| 4 | Isolated execution | One folder per environment for context, snapshots, register, corrections and output. A recording binds to one environment. Final validation rejects a foreign recording id | Code |
| 5 | Narrow, nonblocking clarification | Holds attach to one recording or one field. An individual confirmation covers exactly one recording. Recorded approvals are reused | Code |

## Intake and coverage

| # | Improvement | Mechanism | Enforcement |
|---|---|---|---|
| 6 | Discovery completeness | `discover-set` records method, window, zone and date semantics. Listings record pages and exhaustion. Every candidate gets a disposition | Code records it. The coverage statement names the limit of the method |
| 7 | Immutable snapshot | `pin` writes read-only turns with a fingerprint and detects a changed source, repeated cursors, missing pages and duplicate ranges | Code |
| 8 | Turns and time units | Plaud segment ids are kept. Turn ids are generated in order. Times are checked against the duration. Overlapping speech is counted, not rejected | Code |
| 9 | Five kinds of coverage | `coverage` reports discovery, retrieval, recording completeness, extraction and review checks apart. An abrupt ending stays visible | Code |
| 10 | Global reconciliation after chunking | Chunks keep original turn ids. Each pass must report every chunk. The later-mention scan covers the whole recording | Code, then judgment |

## Identity and transcript quality

| # | Improvement | Mechanism | Enforcement |
|---|---|---|---|
| 11 | Verified context pack | Dated, attributed roster, sites, glossary and program rules. A field with basis `context_pack` is rejected | Code |
| 12 | Speaker labels local to a recording | The speaker map is per recording. Evidence from another recording is rejected. An owner resolved from an unmapped label is rejected | Code |
| 13 | Raw and corrected text apart | Snapshots are read-only. `corrections transcript` stores a corrected reading beside the raw text, with approver, reason and class. Protected classes need a named person | Code |
| 14 | Targeted audio review | `audio request` and `audio resolve` record words, speaker and owner as separate results | Capability. Needs a person with the Plaud app or authorized ASR |
| 15 | Compare providers downstream | `mx_eval.py compare` on downstream metrics with the configuration held fixed | Capability. Needs a second provider's transcripts of the same audio |

## Action and decision extraction

| # | Improvement | Mechanism | Enforcement |
|---|---|---|---|
| 16 | Atomic actions | One deliverable per record, `done_when` required, `COMPOUND` lint | Code, then judgment |
| 17 | Evidence per field | Every cell cites its own evidence. `BLANKET_CITATION` lint | Code, then judgment |
| 18 | Separate state dimensions | Seven state fields on an action, with rules between them | Code |
| 19 | Inquiry apart from outcome | `kind: inquiry` needs `links.outcome`. The report of a sent request cannot confirm the outcome | Code |
| 20 | Decision classes | Six classes. Authority is named or carries the reason it is unknown | Code for structure. Judgment for the class |
| 21 | Multipart questions | Parent and child question records. A parent is answered only when every part is | Code |
| 22 | Conditional work | `condition` with the spoken text. A date rule keeps `normalized` null until its anchor is evidenced | Code |

## Domain and time

| # | Improvement | Mechanism | Enforcement |
|---|---|---|---|
| 23 | Milestone taxonomy | `profiles/fuzzys-toast.json` holds 13 milestones, each with what it is not. A type outside the profile is rejected | Code |
| 24 | Evidenced readiness gates | A blocker names the step it prevents and cites it. Program rules in the context pack carry a date and a source | Code |
| 25 | Typed, conservative dates | Original wording, type, precision, zone basis, ambiguity. Conversions are recomputed with the zone rules for that date. `mx.py tz` | Code |
| 26 | Exact entities and quantities | The operator must match the spoken bound. A site name that fits two stores must be marked ambiguous | Code |

## Changes, history and closure

| # | Improvement | Mechanism | Enforcement |
|---|---|---|---|
| 27 | Final-state review for every type | A later-mention scan over all record types. Each candidate needs a ruling | Code, then judgment. The scan matches shared terms, owners, sites and date words. A bare pronoun reference is left to the reader |
| 28 | Typed change events | Seven event types, each keeping original and changing evidence in order | Code |
| 29 | Only supported fields change | Each event type may touch a fixed set of fields. A conflict keeps both values | Code |
| 30 | Separate time dimensions | Meeting start, event time, effective time, retrieval time and tracker as-of time are separate fields | Code |
| 31 | Closure at the deliverable | Reported, checked and reviewed completion are separate. A transcript cannot produce a closed or verified state | Code |
| 32 | Conservative matching | Identity rests on a stable id, the same source passage, or site, milestone and deliverable. Owner and date never decide it | Code. A person rules on each candidate |
| 33 | Versioned carryovers | New, changed, unchanged, duplicate, canceled, superseded. Silence closes nothing and refreshes no date | Code |
| 34 | Field-authority registry | The profile names the source that owns each field. `source-check` keeps both values and the verification required | Code. Reading the source is a capability |

## Verification and omission recovery

| # | Improvement | Mechanism | Enforcement |
|---|---|---|---|
| 35 | Context-separated passes | Separate packets, restricted agents, and a guard that denies a pass any read outside its packet | Capability. Verified only with the hook log. Otherwise NOT RUN |
| 36 | Mechanical evidence validation | Source, turn, quote, speaker and timestamp bounds are checked against the pinned text | Code |
| 37 | Semantic support | A support verdict and a named risk on every field with evidence. Seven lints | Code, then judgment. A verdict is the reconciler's reading. Scoring it needs human labels |
| 38 | A disposition for every omission | Each inventory item gets one of six dispositions with its evidence | Code |
| 39 | Record structure | Schema, unique ids, valid links, parent and child rules, a reason on every unknown | Code |
| 40 | Routed uncertainty | A ranked review queue. Holds at field level | Code |

## Handoff and correction

| # | Improvement | Mechanism | Enforcement |
|---|---|---|---|
| 41 | Readout from validated records | `render` refuses records that have not passed final validation and writes no free text | Code |
| 42 | Manager and audit views | A three-item readout with full counts, linked to an audit record that lists everything | Code |
| 43 | Actionable uncertainty | Why, what would resolve it and where to look. Stable turn references. Signed URLs fail validation | Code |
| 44 | Corrections survive reruns | A correction is stored with a hash of its evidence and is kept, challenged or orphaned on the next run | Code |

## Operation and Plaud integration

| # | Improvement | Mechanism | Enforcement |
|---|---|---|---|
| 45 | Read-only by tool access | The guard hook denies writes outside the workspace, outbound commands and tools outside the manifest. Pass agents have three tools | Capability. Without hooks the boundary rests on tool grants and instructions, and `tool_guard` reports NOT RUN |
| 46 | Sanitized metadata | Tokens and signed URLs are stripped at capture. Listing titles are dropped. A secret in a record or deliverable fails the run | Code |
| 47 | Idempotent reruns | A run key from source fingerprints and configuration. A repeat needs a reason. A changed source marks earlier items stale | Code |
| 48 | Measured cost | `usage add` records observed calls, tokens, retries and review minutes. No cost is assumed | Code records what it is given. Plaud credits are not visible to it |
| 49 | Packaged around capabilities | Core instructions, profile, schema, validators, adapter and benchmark are separate components. Each run declares its capabilities | Code |

## Evaluation and release

| # | Improvement | Mechanism | Enforcement |
|---|---|---|---|
| 50 | Locked evaluation set | `benchmark/regression/`, `lock.json`, `verify-lock`, and a check for regression text in prompts | Code |
| 51 | Layered, adjudicated corpus | A `layer` on every case and `score --layer`. Annotation rules in the rubric | Process. Only the synthetic layer exists |
| 52 | Field and whole-record scoring | Nineteen metrics, including whole-record correctness | Code |
| 53 | Stage diagnosis | The scorer separates retrieval, interpretation and reconciliation. The rubric defines the audio stages | Code for three stages. Capability for the audio stages |
| 54 | Benefit of each stage | Draft and final are scored apart. Additions, removals and changes by reconciliation are counted | Code |
| 55 | Controlled variations | `mx_eval.py perturb` with five kinds and adjusted gold labels | Code |
| 56 | Gates with uncertainty | `mx_eval.py gate` reports denominators, intervals and whether a target is shown or only met | Code |
| 57 | Prospective pilot | `pilot sample`, `pilot log`, `pilot report` over flagged and unflagged strata | Code. Needs reviewers |
| 58 | Versioning and rollback | `bundle.json`, `bundle lock`, `bundle verify`. Every run records the bundle and model | Code and process |

## Research monitoring

| # | Improvement | Mechanism | Enforcement |
|---|---|---|---|
| 59 | Rank research by evidence | `research add` requires task, dataset, denominator, metric, conditions, status and limitations, and separates new research from guides and announcements | Code |
| 60 | Promote only on demonstrated benefit | `no_change_warranted` is a valid decision. `promoted` needs a benchmark results file | Code |
