# Plaud source handling

Read this before the first Plaud call of a run.

## Tools

The Plaud connector's tools carry a server prefix that varies by install, for
example `mcp__Plaud__get_transcript`. Match on the last part of the name.

| Tool | Use in a run | Why |
|---|---|---|
| `list_files` | Discovery only | Returns ids, start times and durations |
| `get_transcript` | Each manifest recording, after the freeze | The primary evidence |
| `get_current_user` | Optional, to confirm the account | |
| `get_note` | Not used | Notes and summaries are Plaud's reading of the meeting, not the meeting |
| `get_file` | Not used | It returns a signed audio link, which is access material |

A summary can omit a late reversal and state a guess as a fact. Extraction
reads the transcript, and nothing from `get_note` enters a packet.

## Discovery

Use the smallest selection that covers the request.

| Method | When | Limit to state in coverage |
|---|---|---|
| `explicit_ids` | The user named the recordings | No search for other calls was made |
| `full_window_listing` | The user gave a date range | The window is covered only when the last page was reached |
| `name_query` | The user gave a title fragment | `query` matches names only and scans at most 500 recordings |

- `date_from` and `date_to` are inclusive calendar days in the server's
  timezone. They filter on recording time, and regional support varies. Check
  the returned `start_at` values against the window you asked for.
- `start_at` carries no offset. Treat it as UTC until the user confirms.
- Without `query`, page with `page` and `page_size` until a page returns fewer
  rows than `page_size`. Pages are not a stable snapshot.
- With `query`, read `complete` and `note` in the response, and continue with
  `scan_page` when a next scan page is offered.
- An empty result does not show that no related meeting exists. Say that.

A title never decides which employer a recording belongs to. The account can
hold recordings from several employers and from private life.

## Transcript retrieval

1. Freeze the manifest first. The guard refuses `get_transcript` before that.
2. Call `get_transcript` with `block` `transaction` and `limit` 500.
3. While the response has a `next_cursor`, call again with that cursor.
4. Stop when `complete` is true.

`transaction` is the raw transcript. `transaction_polish` is an AI-cleaned
copy, and a cleaning pass can drop a negation or change a number. Cite the raw
block. Fetch the polished block only to compare, and only when it is in the
manifest.

```
mx.py manifest add-source --run <run> --recording <id> --representation transaction --representation transaction_polish
mx.py compare-representations --run <run> --recording <id>
```

Each difference in a negation, modal verb, name, date or number is a candidate
for audio review.

## Getting the bytes to disk

The model must not retype a transcript. Retyping changes words. Use the best
route available and declare it at `run-start`.

| Fidelity | Route | How |
|---|---|---|
| `hook_captured` | The plugin's PostToolUse hook saves each Plaud response | `mx.py ingest --run <run> --captures` |
| `tool_result_file` | The client saved an oversized tool result to a file | `mx.py ingest --run <run> --file <path> --fidelity tool_result_file` |
| `plaud_export` | The user exported the transcript from the Plaud app | `mx.py ingest --run <run> --file <path> --fidelity plaud_export --recording <id>` |
| `model_transcribed` | The model wrote the response to a file itself | `mx.py ingest --run <run> --file <path> --fidelity model_transcribed` |

- Check for `<run>/captures/` after the first Plaud call. If it holds a file,
  the hook is active.
- With no hook, a `limit` of 500 usually makes the result large enough that
  the client saves it to a file and tells you the path.
- An exported file carries no segment ids, so the adapter generates them and
  marks the snapshot.
- `model_transcribed` is the last resort. The run records it, and the review
  queue tells the reviewer to spot-check quotes against Plaud.

## Pinning

`mx.py pin --run <run>` checks the pages and freezes them.

| Problem | Meaning | Do |
|---|---|---|
| `SOURCE_CHANGED` | The content fingerprint differs between pages | Discard staging and retrieve again from the first page |
| `MISSING_PAGE` | A range of items was never retrieved | Fetch it with the right cursor |
| `DUPLICATE_RANGE`, `CONFLICTING_PAGE` | Two pages overlap or disagree | Retrieve again from the first page |
| `REPEATED_CURSOR`, `BROKEN_CHAIN` | A cursor was reused or skipped | Retrieve again in order |
| `TOTAL_CHANGED` | Pages report different totals | Retrieve again |
| `INCOMPLETE` | Fewer items than the total | Continue with the last cursor |

A pin refuses on any of these. It also checks that segment times fit the
recording's duration, because Plaud returns milliseconds and a seconds value
would misplace every citation.

After a pin the run knows:

- the fingerprint of the exact text every citation refers to,
- whether the last turn ends mid-sentence,
- whether another recording in this environment holds the same content,
- whether an earlier snapshot of this recording differs. Items derived from
  the earlier text are then marked stale in the register.

Snapshots are read-only files. A changed source makes a new snapshot beside
the old one.

## Permissions

- Give the run read access to Plaud and nothing else it does not need.
- The guard hook denies sending, scheduling, ticket and tracker tools while a
  run is open. Where hooks do not run, that boundary rests on which tools the
  session has, so the user should not attach write connectors to an
  extraction session.
- Turn off auto-approval for any Plaud Routine or scheduled automation that
  can act on an extraction. Output stays a draft until a person reviews it.
- Signed URLs, tokens and cookies are stripped from every capture, and a
  record that contains one fails validation.

## Cost

- Reading a transcript through the connector is the only Plaud operation a
  run performs. This tool cannot see Plaud Work Credits. Read the credit
  balance in Plaud before and after a run if the figure matters.
- `mx.py usage add` records what was observed, such as calls, tokens, retries
  and review minutes. The audit record prints only recorded figures.
- A second run over an unchanged recording with an unchanged configuration is
  refused unless `run-start` was given `--reason`. Reuse the first run's output.
