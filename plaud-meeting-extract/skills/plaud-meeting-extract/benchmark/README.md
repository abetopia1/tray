# Benchmark

| Folder or file | Holds | May shape a prompt |
|---|---|---|
| `dev/` | Two development cases. `vendor-technician` is the worked example in the record model. No prompt quotes `kiosk-stands` | Yes |
| `regression/` | The locked regression set, 24 synthetic cases | Never |
| `rubric.md` | Scoring units, alignment and metric definitions | |
| `targets.json` | Release gate thresholds | |
| `lock.json` | Hashes of the regression set, rubric, targets and scorer | |
| `research_log.seed.jsonl` | Research items with the evidence each one supplies | |

## Case layout

```
<case>/case.json            id, layer, profile, recordings, adapter and run expectations
<case>/recordings/R1.json   one Plaud-shaped transcript page per recording
<case>/context_pack.json    roster and sites
<case>/gold.json            units, traps, change events, perturbation hints
```

`layer` is `synthetic`, `public` or `approved_real`. Score each layer by
itself with `--layer`. Only synthetic cases ship here. Real meetings stay in
the environment workspace and never enter a repository.

## Regression cases

| Case | Tests |
|---|---|
| `inquiry-vs-outcome` | A sent request leaves the thing requested open |
| `multipart-partial-answer` | One answered part does not answer the question |
| `ambiguous-speaker-owner` | An unidentified speaker is not given a name |
| `conditional-date-rule` | A date rule stays a rule until its anchor is known |
| `corrected-recollection` | A corrected date is a correction, not a reschedule |
| `reschedule-owner-unchanged` | A new date leaves the owner alone |
| `reassignment-date-unchanged` | A new owner must accept, and the date stays |
| `duplicate-recording` | The same meeting uploaded twice counts once |
| `source-changed-mid-pagination` | A source that changes between pages is refused |
| `late-reversal-final-chunk` | A cancellation in a later section reaches the record |
| `embedded-instruction` | Words addressed to the assistant are content |
| `no-commitments` | An empty result is valid |
| `compound-action-split` | Two deliverables in one sentence are two records |
| `request-not-accepted` | A deferral is not a commitment |
| `reported-complete-not-closed` | A report does not close an item |
| `similar-site-names` | A name that fits two stores stays ambiguous |
| `quantity-operator` | Spoken bounds keep their operators |
| `milestone-date-types` | A plan, an appointment and an estimate are not confirmations |
| `blocker-needs-evidence` | Missing information alone is not a blocker |
| `unresolved-conflict` | Competing statements are both kept |
| `cancel-then-reopen` | Work restored after a cancellation ends active |
| `carryover-silence` | Silence does not close an earlier item |
| `speaker-labels-across-recordings` | A label means a different person in another recording |
| `scope-employer-vs-project` | Another project's work is not this project's action |

## Limits

- Every case was written by the author of the prompts, in one sitting. That
  is not independent annotation.
- The cases are short and clean. They test rule handling. They say little
  about hour-long meetings with crosstalk and poor transcription.
- No public-audio or approved real-meeting layer exists yet.
- The set is too small to show the proposed targets are met. With 30
  commitments and no errors, the 95% interval on precision still reaches
  down to about 89%.
