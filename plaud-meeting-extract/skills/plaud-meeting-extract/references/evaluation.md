# Evaluation and release

Read this before scoring a version, changing a prompt or comparing two
configurations.

```
EV="python3 ${CLAUDE_SKILL_DIR}/scripts/mx_eval.py"
```

## Two sets, kept apart

| Set | Path | Use |
|---|---|---|
| Development | `benchmark/dev/` | Tuning prompts, smoke tests, worked examples |
| Regression | `benchmark/regression/` | The release gate. Locked |

A regression case that shaped a prompt is development data from then on, and
its score no longer measures anything. So:

- Never paste a regression transcript or its gold labels into a prompt, a
  reference file or a subagent instruction other than the case's own packet.
- Never tune a prompt against a regression failure. Write a new development
  case that shows the same failure, tune against that, then rerun the gate.
- `$EV verify-lock` fails when a regression sentence appears in a prompt or
  when a case, the rubric, the targets or the scorer changed.

Running the regression set costs model calls for every case. Run it when the
user asks for a gate run, not as a routine step.

## Running a case

```
$EV prepare --case benchmark/regression/<case> --results <results dir> --model <model id> --cap isolated_calls=subagent
```

This builds a workspace under `<results dir>/mxhome`, pins the case's
transcript through the real adapter and prints the two packet folders. Set
`MX_HOME` to that workspace, then run steps 6 to 9 of the skill workflow on
the printed run folder. The run is an ordinary run, so every check applies.

## Scoring

```
$EV score --results <results dir> --split regression --model <model id> [--layer synthetic] [--labels labels.json]
```

The report gives each rate with its numerator, denominator and 95% interval,
for the final records and for the draft. `benchmark/rubric.md` defines every
metric.

| Section | Reads |
|---|---|
| Metrics | Final records against gold |
| Draft column | The draft pass alone against gold |
| Stage benefit | Final minus draft, plus what reconciliation added, removed and changed |
| Where items were lost | Whether both passes missed a unit or reconciliation dropped it |
| Adapter and run checks | Pagination, duplicates, manifest and history expectations |

Semantic support prints as not scored until a person supplies labels.

`record_precision` counts every record with no gold unit as an error, and no
gate uses it. A run can record a defensible item the gold omits, so read the
failure list before treating a low value as a fault in the run. When the
record is defensible, add an optional unit to a development case. A locked
case changes only with a new benchmark lock.

## Release gates

```
$EV gate --scores <results dir>/scores-regression.json
```

| Status | Meaning |
|---|---|
| PASSED | The observed rate meets the target and so does the interval |
| MET, NOT SHOWN | The observed rate meets the target and the interval reaches past it |
| FAILED | The observed rate misses the target |
| INSUFFICIENT DATA | The denominator is below the gate's minimum |
| NOT RUN | No data for the metric |

`benchmark/targets.json` holds the thresholds. Three of them are the targets
the audit proposed. They are targets, and no run has shown this tool meets
them.

- Zero errors in a small sample is not a negligible error rate. With no
  errors in n trials the 95% upper bound on the true rate is about 3 divided
  by n.
- State results with their denominators. Report synthetic, public and
  approved real layers apart.

## Perturbations

```
$EV perturb --case <case> --kind <kind> --out <new case dir>
```

| Kind | Change | What must happen |
|---|---|---|
| `rename-speakers` | Speaker labels renamed consistently | Nothing changes |
| `insert-chatter` | Irrelevant turns inserted | Nothing changes |
| `move-correction-last` | A correction moved to the end | The final state is unchanged |
| `will-to-might` | A commitment weakened to a possibility | Only that record loses its commitment |
| `drop-evidence` | The words stating one field removed | Only that field becomes unknown |

The tool rewrites the gold labels to match. A perturbed case gets a new id and
new recording ids, so it runs in its own environment. The last three kinds
need a hint in the case's `gold.json`.

## Comparing configurations

```
$EV compare --a <scores A> --b <scores B>
```

- A comparison changes one thing. The tool refuses when the two score files
  differ in bundle, lock or split, unless you pass `--allow-config-diff`.
- To compare transcription providers, hold the bundle and the model fixed,
  ingest each provider's transcript of the same audio, and compare the
  downstream metrics. Missed commitments, invented commitments, wrong owners
  and wrong final states decide it. A word error rate does not.
- Overlapping intervals mean no difference was shown.

## Versioning and rollback

`bundle.json` versions seven components.

| Component | Files |
|---|---|
| `core_instructions` | `SKILL.md`, `references/reconcile.md`, `references/plaud.md` |
| `prompts` | The two pass prompts and the record model |
| `domain_profiles` | `profiles/*.json` |
| `schema` | `schemas/*.json` |
| `validators` | `scripts/mx.py`, `scripts/mxlib/*.py` |
| `source_adapter` | The Plaud adapter and the two hooks |
| `benchmark` | The scorer, rubric and lock |

Every run records the bundle hash, each component's hash and the model id.

To change a component:

1. Bump its version in `bundle.json` and note the change in `CHANGELOG.md`.
2. Run `$EV verify-lock`, then a gate run on the regression set.
3. Compare the new scores with the last locked scores using `$EV compare
   --allow-config-diff`. A drop in any gate metric is drift to investigate
   before release.
4. Run `mx.py bundle lock`.

`mx.py bundle verify` reports which components differ from the lock. To roll
back, check out the last tagged release of the plugin folder and run `bundle
verify`. Environment data is untouched by a rollback, because it lives under
`$MX_HOME`.

## Prospective pilot

Extraction stays draft-only during a pilot.

```
mx.py pilot sample --env <id> --rate 0.2 --seed <n>
mx.py pilot log --env <id> --run-id <run> --record A-003 --stratum <flagged|unflagged_sample> --verdict <correct|corrected|wrong|missing_item> --minutes <n> --reviewer "<person>"
mx.py pilot report --env <id>
```

The sample holds every record in a review queue and a random share of the
rest. The unflagged sample is what shows whether the queue misses errors. The
report gives correction rates with intervals and total review minutes for
each stratum.

## Research log

```
mx.py research add --file entry.json
mx.py research list
```

An entry needs the task measured, dataset, denominator, metric, comparison
conditions, publication status, limitations, implication and decision. Write
"not reported" where the source gives no figure.

| Decision | Requires |
|---|---|
| `no_change_warranted` | Nothing more |
| `experiment_proposed` | Nothing more |
| `promoted` | A benchmark results file that shows the benefit |

A paper can justify an experiment. Only a measured gain on the locked set
justifies a production change.
