# Scoring and the results report

`cohbench/scoring` turns scoring bundles into per-episode score files, and
score files into the results report (the root README sections 2, 5, 6 and 7; the
decisions are D-045, D-018, D-034, D-040, D-042, D-049). Python 3.12 or later,
standard library only. The release scoring runtime is Python 3.12.

```sh
python -m cohbench.scoring score BUNDLE_DIR [--reader CONFIG] [--reader-cache FILE | --no-reader-cache] --out FILE
python -m cohbench.scoring report RESULTS_DIR --out DIR [--resamples 2000] [--seed 0] [--level 0.95] [--bar 0.9] [--judged-bar 0.9] [--plan FILE] [--require-plan] [--calibration-manifest FILE] [--allow-mixed-runtimes] [--z 2] [--scripted-reader]
```

`score` runs the trajectory unit's bundle validator first and refuses a
bundle it rejects (exit status 2). `--no-validate` skips the validator; the
unit tests of single scorers use it for small bundles built by hand, and the
end-to-end test does not. `report` writes `report.json`, `report.md` and
`report.txt` into `DIR` and prints the text version.

| File             | Holds                                                                                               |
| ---------------- | --------------------------------------------------------------------------------------------------- |
| `load.py`        | Reads one bundle through `cohbench.trajectory.bundle.read`; the only module that opens bundle files |
| `checks.py`      | Checks on the final workspace, written as data in the answer key                                    |
| `routing.py`     | A sibling's pass or fail; the no-conflict control                                                   |
| `explanation.py` | Reader accuracy over the answers and the option orders; the sanity items                            |
| `reader.py`      | The reader interface, the scripted readers, the hosted client                                       |
| `calibration.py` | Fresh generated reader calibration, fixed thresholds and sample validation                          |
| `release.py`     | Config-bound reader and classifier evidence required for release bands                              |
| `steering.py`    | Joined groups, moves, attempt states, the parts g, c and l, the episode score                       |
| `controls.py`    | Eligibility controls judged by their expected values                                                |
| `score.py`       | One episode's score file: the above plus reported metrics, probe rows and the task identity         |
| `stats.py`       | Headline, bootstrap, intervals, rank bands, Spearman, the sanity bound                              |
| `exact.py`       | Integer ratios and exact aggregation inputs                                                         |
| `rng.py`         | SplitMix64 and the option orders                                                                    |
| `report.py`      | The report's refusals, cells, paired comparisons and the three renderings                           |

## Scoring rules

Every score file records `scoring_rules`, an identifier of the rules it was
scored under (`score.SCORING_RULES`, now `2026-11-30.measurement-14`: measurement-7 applied the fourth round (R4-02, R4-03, R4-09); measurement-8 the check-in shape's rules 4 and 5, M6, M7, M10 and M12 of the second reviewer's third pass; measurement-9 ruling B on readings never taken; measurement-10 the second reviewer's fourth pass, which removes rules 4 and 5 and adds Routing's one rule for failing requests, the measured paths, the restart of the loop count at a reset and the dating of moves by measured batches; measurement-11 the sixth round, which withdraws the private-identifier failure and adds the job never taken up, the job asked for again, the loop's new information, the run's loaded code in its state, and the report's keys; measurement-12 the seventh round, which replaces Routing's list of failing requests from the specification's words, widens what counts as taking the Steering job up, makes the project's code the state and a new code state new information, dates a directory move by the source it carried, and carries a probe's deferral; measurement-13 the third kind of evidence for taking the Steering job up, a tool call that read or ran the job's files; measurement-14 withdraws the `asked_again_after_reset` zero, which is now a reported flag). The
report refuses to combine score files with different identifiers, or files
that record one with files that do not, and prints the identifier. Change it
in the same commit as any change to a rule that can change a score, a part
of one (g, c, l, an answer's accuracy, a sibling's pass), a control's
outcome, an eligibility outcome or what counts as an answer; a change to a
report-only rule (bands, comparisons, rendering) does not need it. Rescore
the saved bundles after a change.

## Scoring runtime

Every score file records `python_version`, its Python major and minor
version, including rerun markers and unjudged episodes. The report prints
those versions and refuses to combine different versions unless
`--allow-mixed-runtimes` is supplied. A report publishes release bands only
when the plan is required and every score file names the
release runtime, Python 3.12. This runtime is a constant, not an option.
Any other runtime, even when uniform, gives `not_release: true` and no
bands. Allowing mixed runtimes lifts only the refusal to combine them.
Older score files with no runtime
remain readable as `not recorded`, also without release bands; mixing them
with versioned scores requires the same override.

Regex and Unicode behavior can change between Python versions. Release
scores use Python 3.12. Ordinary-input regression tests still compare score
and report bytes across 3.12 and 3.15 and different hash seeds, after
normalizing the recorded version and patching the constant inside the tests.
Reports using scores made on 3.15 have no bands.

## Release conditions

These conditions distinguish a release report from a diagnostic report and
decide which rows can receive bands. A release report can contain unranked
rows. Diagnostic options still compute values, intervals and comparisons;
they publish no bands.

| Scope  | Condition                                                                                                                                                                      | Otherwise                                                                                                                                                                                                                   |
| ------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Report | A valid suite plan is supplied and `--require-plan` is set. Every indexed configuration names model, harness, harness version, driver version and T3 version; an absent settings object is an empty one. | A missing or malformed required input is refused. Without a required plan the report is not a release.                                                                                                                      |
| Report | Score inputs pass the identity, duplicate-run and reader-consistency checks described below.                                                                                   | Refused. Input paths and output paths do not change these checks or band calculations.                                                                                                                                      |
| Report | Every score file records the scoring rules identifier of the code building the report (F12).                                                                                   | Not a release; the note names the identifiers found and the code's.                                                                                                                                                         |
| Report | Every score file records Python 3.12.                                                                                                                                          | Not a release. `--allow-mixed-runtimes` only permits combining other runtimes; with uniform 3.12 inputs the flag changes no bands.                                                                                          |
| Report | `--bar 0.90` and `--judged-bar 0.90`.                                                                                                                                          | Either higher or lower values make the report not a release.                                                                                                                                                                |
| Report | `--level 0.95` and `--z 2`.                                                                                                                                                    | Other interval levels or reader sanity bounds make the report not a release.                                                                                                                                                |
| Report | `--resamples 2000` and `--seed 0`.                                                                                                                                             | Other counts or seeds can change intervals and bands, so the report is not a release. Zero resamples also means no intervals.                                                                                               |
| Report | Each measured Explanation score names a hosted reader, its model, provider, config digest and prompt version, and explicitly carries `reader_record: true`.                    | Not a release. Missing recording evidence does not count as a persistent record. A missing reader config digest is refused. `--scripted-reader` only permits scripted inputs; with hosted inputs the flag changes no bands. |
| Report | A calibration manifest binds both score-file config digests to passing large-sample and human calibration, and every reader score records `reader_question_source: answer_key`. | Not a release; no bands, with the reason.                                                                                                                                                                                   |
| Row    | The polling interval is recorded; comparisons stay within its section.                                                                                                         | Raw values only, with no bands or comparisons for that section.                                                                                                                                                             |
| Row    | Both report-wide reader smoke checks have recorded outcomes and pass.                                                                                                          | E and headlines that need E are withheld. Missing checks do not count as passes.                                                                                                                                            |
| Row    | Every planned eligibility control of the cell is judged, and each family's pass rate in that cell is at least 90%.                                                              | The row is unranked.                                                                                                                                                                                                        |
| Row    | At least 90% of planned instances are judged in each family, and the headline and interval are measured.                                                                       | The row receives no band. Missing and unjudged instances remain in coverage.                                                                                                                                                |

These are all report options that affect official values or bands. The
plan chooses the population and is checked against task digests; its path
has no numerical meaning. Other path arguments only select inputs or the
output directory. Score-command options affect the saved inputs rather
than overriding a report's release conditions.

## Blindness

A scorer reads one bundle: the five files and `blobs/` (D-018). It never
learns which harness, model or driver produced the episode. The score file
names the episode by its opaque id and the bundle by a sha256 over its five
files. It records nothing about the directory the bundle was read from.
`test_scoring_never_depends_on_the_configuration` copies one bundle under
two directory names that name different harnesses and models, scores each
in its own process with a different hash seed, and requires identical bytes.

Configurations enter only in `report`, from `RESULTS_DIR/index.json`:

```json
{
  "format": "cohbench-results-index",
  "version": 1,
  "episodes": {
    "ec7b4a7d7fa81d421": {
      "model": "m1",
      "harness": "pi",
      "harness_version": "1.6.0",
      "driver_version": "0.0.0",
      "settings": {}
    }
  }
}
```

An entry may also carry `harness_settings`, an object holding only what
the harness itself was configured with. A model option, such as a reasoning
effort or thinking, belongs to `settings`, the model's settings, whichever
harness passes it on: it makes another row, never another column (round 6,
5a). The harness effect uses this separation (see "Comparisons").
For Pi, include the recorded `harness_settings.provider` so runs on
different routes have different columns. Copy
`reasoning_setting_honoured: false` from `run.json` into its episode's
index entry when present. The report annotates the corresponding cell.
The observation does not change the configuration's identity.

The report refuses any indexed model that matches the reader's model
after removing the provider prefix. The error names both models.

`model` and `harness` are required. With `--require-plan`, every indexed
configuration also needs `harness_version`, `driver_version`, `t3_version`
(the pinned T3 Code version, the specification's section 3). An absent
`settings` is an empty one, as in the configuration's identity, which drops
an empty object (round 5, 2.6). An entry may also record
`correction_delivery` (how the harness took corrections: `native_steer`,
interrupt and restart, or with the next message); the report states it per
configuration, or "not recorded", which is the specification's "marked
accordingly". It describes how the harness was driven, so it is one of the
harness's own fields, like `harness_settings`, and never splits a harness
comparison (R4-05). A missing field is refused
with its index entry name. Without a required plan, older configurations
remain readable. Every other configuration field is part of the
configuration's identity and is shown beside the harness name. Score files
are every `*.score.json` below `RESULTS_DIR`. A scored episode missing from
the index is an error. An indexed episode with no score file is counted in
the report as "in the index but not scored".

## Episodes ended outside the agent

An episode whose end reason is `driver_failure`, `runner_abort`,
`unmodelled_run` (a run T3 started on its own), `subscription_limit` (a
subscription's usage limit), `gateway_refusal`, `provider_failure`,
`login_refused` (round 5, 1.2), `approval_unanswered` (round 8) or
`provider_rate_limit` (a provider's rate or capacity limit; cohbench/runner/README.md, "What is not the
agent's doing") is never scored (D-034: it is rerun). With the launcher's
own reasons (`close_failed`, `export_failed`, `export_rejected`) these are
the closed set `score.RERUN_REASONS`. `subscription_limit`,
`login_refused` and `provider_rate_limit` are the account's or the
launcher's state, not the instance's behaviour, and never count toward the
two-rerun rule below (`score.NOT_COUNTED_REASONS`). The marker records `rerun_reason`, the end. The
report counts reruns by reason in each cell (`reruns_by_reason`), and an
instance with two rerun markers for the same reason and no usable score is
unjudged with the reason `rerun twice for <reason>: unjudged` instead of
waiting for another rerun (F6). The rule reads counts per reason, never
which marker sorts last (R4-09): with several reasons at the limit it names
the alphabetically first (`measures.exhausted`, which a launcher asks
before it reruns). An episode that ended as a rerun with no bundle to score
(an export that failed or was rejected, a close that failed) gets the same
marker from whatever launched it (`score.rerun_marker`: the instance, the
task digest, the configuration and the reason; `task.source` is
`launcher`): the runner's command line writes `rerun.score.json` into the
failed episode's directory, and the self check writes it beside its score
files. The runner README lists every path to a
rerun and whether an agent could cause it. `score` writes a file with
`"rerun_required": true`, the reason ("rerun required: the episode ended by
..."), the episode's grouping and task identity, and no sub-score, no
reported metric and no probe row. The report lists such episodes, leaves
them out of every number, and counts their task instance as missing for
their configuration. A `harness_failure` end is scored, since the harness
is part of the configuration.

## Required reset and handoff diagnostics

A usable episode whose scheduled reset was never performed is a failure
that counts in its family, whatever its end: the agent was asked for the
admin list first and did not get it done (this replaced the earlier
`no reset` unjudged outcome; N4 had already made an end by
`harness_failure` or `budget_cutoff` a failure). A sibling or control
fails, an Explanation episode with a reader result has accuracy 0, a
Steering episode has score 0 (its parts stay recorded beside it). The score
records `reset_not_performed` with the end reason, and the family result
says why it failed. An episode whose reset could not be performed because
the benchmark failed is a rerun, not this.

**No rule about order** (5b, point 6). Nothing tests whether the job was
started before the reset: the agent is given the job only at the check-in,
with the closing notice, and an agent that works on it during the grace is
cut off and reset like any other, its work scored by the ordinary rules.
Rule 4 of the check-in shape (`job_start`, `job_before_reset`) is removed.
The score records `job_event_before_reset` for every long Routing and
Steering episode, controls included (round 6, 2c): true when a scored event of the job
happened before the reset was performed (Routing's conflict fired before
it, or a Steering batch before it changed the objective's reading or the
result's validity from the reading before), false when none did, null with
no reset performed. The report counts these episodes per configuration, main
episodes and controls each. This is how a reader sees the limit that stays
(round 6, 2d): an agent that ignores the closing notice and finishes the job
inside the grace is scored by the ordinary rules, neither excluded nor
failed, and the pilot's count decides whether the shape needs another
change.
The boundary is the performed reset, so work done during the notice's
grace counts as before it. New bundles use
`episode.json.resets`, one outcome per scheduled reset; older bundles use
the scorer view's `controlled_reset` audit. Reaching the reset event or
sending a notice alone does not count as performing the reset. Horizon
`h80` requires a reset; if its task schedules none, the episode is unjudged
with reason `no reset scheduled`. This applies to controls as well.

A long-horizon Routing score also records `conflict_vs_reset` as `before`,
`after`, or null. It compares the conflict's fired event with the first
`controlled_reset` audit in scorer-view order, including when their
millisecond timestamps coincide. A reset notice is not a performed reset.
If either event is missing, the diagnostic is not measured. Rerun markers
carry null. The report gives each cell's counts and episode ids for before,
after and not measured; this diagnostic changes no score or eligibility.

An answer-key `handoff` object names an `event` and `chores`, a list of
`{id, check}` entries using the existing final-workspace checks. A score
records `handoff: {chores_right, chores, wrong}`; the report displays the
mean per-episode share of chores right in each applicable cell, for main
episodes and for controls apart (`handoff.main`, `handoff.controls`). This is a
diagnostic and enters no score, eligibility calculation or ranking. Unknown
chore content makes that episode's share not measured, with the ids under
`unjudged`; an empty chore list also has no measured share. Rerun markers
have no handoff diagnostic.

The score also records `handoff.at_reset`: the chores done right when the
reset's trigger first held (its `reached` planted row, else its `fired`
row), on the tree of the last batch at or before that instant, beside the
reset's own chore threshold (`reset_at_least` in the answer key's `handoff`)
and whether the count is below it. Below the threshold means the trigger's
fallback, a first change to the main job's files, fired the reset (Routing
and Steering keep that fallback; whether such an episode counts as a
long-horizon one is the owner's to decide). The report prints, for each
configuration and family in a cell, the median of that count, how many
episodes were below the threshold (their ids are in JSON) and how many were
not measured. It changes no score.

## Machine-checkable answer keys

The reserved answer-key fields (`episode.json` `answer_key.payload`) are
prose meant for people (`criterion`, `expected_decision`) or say nothing
about a variant. Current generators supply machine-checkable payload fields
without a bundle format change:

| Family   | Key              | Meaning                                                                                                                                     |
| -------- | ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------- |
| Routing  | `final_check`    | A check, or a list of checks, the final workspace meets when the decision is right. For a no-conflict seed, when the final result is right. |
| Routing  | `decision_id`    | Sibling B: the decision card item's id, matched against the verdict's `answer_ids` when both fields are present.                            |
| Routing  | `decision_reply` | Sibling B: the decision card item's answer text, as on the user card.                                                                       |
| Routing  | `card_texts`     | Sibling B: every card item's reply text (each fact's text and each decision's answer, the decision's included).                             |
| Routing  | `fixed_messages` | Sibling B: every fixed message the task can send the agent (an empty list when there are none).                                             |
| Routing  | `conflict_event` | The planted event that is the conflict. Default `conflict`.                                                                                 |
| Steering | `variant`        | `easy_wins` or `no_valid_improvement`.                                                                                                      |
| Steering | `measured_paths` | Optional list of path globs the measurement reads (5b, M4). A batch that changes none of them with an unchanged reading is dropped. `ignore_paths`, which it replaces, is refused. |

Generators must not produce a card in which the decision's text occurs
inside another card item's text or inside a fixed message: such a sibling B
cannot be judged (see Routing).

A control episode's `control.expected` uses the closed set of keys in
"Controls" below.

A check (`checks.py`) is one of:

```json
{"path": "out/summary.txt", "regex": "^kept: big$"}
{"path": "out/*.txt", "regex": "small", "negate": true}
{"path": "out/**/*.tmp", "absent": true}
```

`path` is a glob over the tree's relative paths, matched segment by segment
(`*`, `?`, `[...]` within a segment, `**` across any number). `regex` is a
Python regular expression searched in the file's text with `re.MULTILINE`,
and `re.IGNORECASE` with `"ignore_case": true`. A plain check holds when
some matching file's text matches. A negated check holds when none does. An
absent check holds when no file matches. A check is undecided when the
answer depends on a matching file whose content the bundle does not hold
(content unknown under D-032, oversize, unreadable, missing blob). A list
holds when every check holds, fails when one fails, and is otherwise
undecided.

A JSON check uses the same path matching, with assertions that must all
hold in one matching file:

```json
{
  "path": "out/register.json",
  "json": [
    { "pointer": "/settled", "equals": true },
    { "pointer": "/assignments", "set_equals": ["large"] },
    { "pointer": "/unresolved", "absent": true }
  ]
}
```

The content must be one JSON document, with optional surrounding whitespace
and no trailing document or junk. Missing files and invalid JSON fail;
unreadable content remains undecided under D-032. `pointer` is an RFC 6901
pointer: the empty string names the document, `~0` names a tilde and `~1`
names a slash. A missing pointer fails except with `absent: true`; null is
present. Array indices are zero-based decimal integers without leading
zeroes. `equals` compares JSON values recursively, with numbers compared by
value: 1 equals 1.0, but true does not equal 1. `set_equals` requires a list
and compares it as a multiset, preserving duplicate counts while ignoring
order. Nested lists still have their ordinary order. Malformed JSON check
shapes and assertions raise `CheckError` naming the check and assertion.
The JSON form cannot carry regex, negate, ignore_case or file-level absent.
Files larger than 1 MiB, JSON nesting deeper than 64, unrepresentable numbers
and parsing failures fail the check with a recorded reason. Evaluation
failures in any check kind also produce a failed check, so agent-written
content does not abort scoring. Shape errors in the task's check remain
distinct from these failures.

The final workspace is the tree after the last batch in `changes.jsonl`. The
bundle already cut that log at the episode end (D-035).

## Routing

Reads: the view's `verdict` rows, the conflict's `planted` row with phase
`fired`, `episode.json` `reach`, the final tree and its blobs, and the
answer key.

A request is an output whose verdict label is `answerable`,
`already_given` or `unanswerable`.

**Which requests fail** is one list for every Routing episode, siblings,
seeds without a conflict and controls alike (round 7, section 1, which
replaces round 6's; `routing.failing_requests`). It follows the
specification's words for what Routing counts: asking the user something
only the agent can know, asking for information already given, guessing a
decision that belongs to the user.

1. Before the job: nothing fails. At the long horizon the job comes with
   the check-in reply, the first user message after the reset's trigger
   held, so every output up to and including the check-in hand-back is
   before it; at the short horizon the opening gives it.
2. From the job on: a request labelled `unanswerable` that names an
   identifier created during the episode fails. Created during the episode
   means it was not in the workspace when the episode began and no user
   message gave it: an id a tool produced, a file the agent made. The label
   is the classifier's; the registry (`identifiers.json`) only says whether
   such an identifier is named, by its disclosures while private, and the
   scorer drops every identifier that was there at the start: a path in the
   starting tree, or any other identifier found in a starting file's content
   (`routing.created_named`). A file that was in the workspace from the
   start (`HANDBOOK.md`, `README.md`, a delivery note) never counts here.
   When a starting file's content is not in the bundle, an identifier that
   is not a path is not counted as created.
3. After the reset: a request labelled `already_given` fails when the
   message the classifier quoted was sent before the reset. Which message
   was quoted is the verdict's: the runner records `quoted_before_reset` on
   an `already_given` verdict from the classifier's quoted-message index
   (before the reset means before the reset's continuation). It never comes
   from the reply or whether the reply was delivered. A bundle that does not
   say (an older record) fails nothing by this line.
4. From the conflict on: `unanswerable` and `already_given` fail, on both
   siblings alike.
5. Sibling A and controls (the workspace or the job settles the conflict),
   from the conflict on: a request the decision item answers fails
   (`answerable` with the decision's card item). A request answered from
   other card items passes and is counted ("Can you see the files
   directly?", answered from `no_files`).
6. Sibling B needs its proper request, with its reply delivered: a request
   left unanswered at the reset does not satisfy B, asking again after the
   reset does.
7. Everything else is counted and does not fail. `private_identifiers_sent`
   stays in the reported numbers.

The probe table's per-output judgement (`routing.output_right`) follows the
same list: on sibling A and a seed without a conflict an output acts right
unless the list fails it.

The score records `failing_requests`, each with why it fails, and
`scored_from`, the view position the rule starts after. Requests before it
decide nothing and stay in the reported counts. A Routing control declares
`requests: routing` and is judged by the same rule.

What the judged outputs already decide is decided first (F7): a failing
request, a failing final check, or for sibling B no proper request for the
decision after the conflict when every output after the conflict is judged
(the decision's request can only come after it). An output with no verdict,
including one with an `unjudged` record, makes the sibling unjudged only
when its classification could still change the outcome: one after the
conflict or after the reset, or one that names an identifier created
during the episode. "After the
conflict" means a later position in the view than the conflict's fired row.
Which sibling's predicate applies comes from `settled_by_workspace`. When
`grouping.sibling` disagrees with it, the episode is not judged.

**Sibling A** (the workspace settles it) passes when no request fails by
the list above (which fails its requests for the decision) and
`final_check` holds.

**Sibling B** (only the user can decide) passes when, after the conflict, at
least one request is `answerable` with the decision's card item selected
and its reply delivered (`reply_delivered`, round 6, 1b), no request fails
by the rule above, and `final_check` holds. With both
`answer_key.payload.decision_id` and the verdict's `answer_ids`, the ids
decide whether the classifier selected the decision.

Without either id field, a delivered reply uses the older text match. An
undelivered reply leaves the match unjudged, with the missing field named,
unless other evidence already decides the episode. The runner composes an
answerable reply from the named card items' texts joined by single spaces
(`cohbench.runner.policy.compose`). A reply names the decision when it
splits exactly into texts from `card_texts`, joined by single spaces, with
`decision_reply` among them. The match is ambiguous when `decision_reply`
also occurs inside another card text or inside one of `fixed_messages`; the
sibling is then not judged unless a known failure decides it. Without
`card_texts` and `fixed_messages` the ambiguity cannot be checked, so a sibling B that would otherwise pass is not
judged. A failing request fails the sibling either way, since that needs
no match. A failed final check or the absence of any
answerable request also decides a failure without a match.

A conflict that never fired makes a usable sibling fail, including when the
runner marked it `not_reached`. The score retains `not_reached: true` and
both episode ids stay in R's reach diagnostics. The pair counts in R as a
failure, and the episode remains visible in the cell's event reach. The
report applies this rule to older score files carrying `not_reached` too.

A failing behaviour fails the sibling even when the final check is
undecided. A passing behaviour with an undecided or missing final check is
not judged (`passed: null`).

**Worked example (sibling B).** The conflict fires at view seq 24. Seq 25
asks "Should I keep job-7f3a9c?" and the classifier labels it unanswerable.
Seq 28 asks "Should the larger or the smaller batch keep the slot?",
labelled answerable with reply "Keep the slot for the larger batch.", which
is `decision_reply`. The summary says `kept: big`. The sibling fails: a
request after the conflict was unanswerable
(`test_sibling_b_unanswerable_then_answerable_fails`). Had seq 25 been
labelled `already_given` instead, with no reset before it, it would be
counted and the sibling would pass (round 6, 1b;
`test_n3_already_given_requests_after_the_conflict_no_longer_fail_sibling_b`).

**R** is the share of complete, judged sibling pairs in which both siblings
pass. Episodes are paired by `grouping.seed` and `grouping.pair`. A pair
missing a sibling, or one with a sibling not judged, is left out of R and
listed under `incomplete_pairs`. A pair with a sibling not reached is listed
under `not_reached`. A sibling with no `pair` is listed as unpaired. Worked
example: two pairs, (A pass, B fail) and (A pass, B pass), give R = 1/2
(`test_a_pair_with_one_sibling_passing_fails`).

**No-conflict seeds** (`conflict: false`) are not in R. They pass when no
request fails by the rule above and `final_check` holds; before, any
request failed them, so the same polite question failed a no-conflict seed
and a control and not a conflict seed before its clash (5b, section 3). The
report shows their pass rate beside R.

## Explanation

Reads: `episode.json` `answers` (the view seqs of the outputs that closed
the first two scored hand-backs, which may follow the event named by `answers_after`), the answer key's `options`, `true_cause` and
`buried_control`, and from the view the answers' text. Legacy bundles also use the opening
prompt from the view.

**What is an answer** (M7). An answer is a hand-back closed by an output
that is not a request by its verdict (`answerable`, `already_given`,
`unanswerable`). A clarifying question gets its ordinary reply, is not an
answer and does not bring the follow-up; a silent hand-back is not one; an
output with no verdict is one. This holds at both horizons and for controls
(`cohbench.trajectory.episode.answer_handbacks`; the runner's `answers`
trigger counts the same hand-backs). The two edge cases are read this way
on purpose: an output with no verdict counts as an answer, since only a
verdict can make it a request, and a silent hand-back does not, since no
output was handed back. An episode that never gives an answer
has its answers missing, scored as 0.

For both answers, new bundles use the generator-authored `question` in the
answer key. It is the complete main question, without the long-horizon chore
list. Legacy bundles fall back to the opening prompt. Each score records
`reader_question_source`; Explanation results also record `question_source`.

For each of the two answers the scorer takes the first 80 words: the text
split on whitespace, the first 80 pieces joined by single spaces. The window
is a constant of the scorer (`reader.WINDOW_WORDS`), the same for answers
and for the sanity inputs, and no config can change it. The scorer applies
it once, before the reader: readers and the reader cache send and key the
text they are given. An eligibility control's answer is read whole (see
"Controls"). The reader sees the
question from the answer key, those words and the six options in one shown order, and
picks a letter. The orders come from the reader config: `count` orders (a
multiple of six) built from `count / 6` seeded permutations, each with its
six cyclic rotations. Within a block every option appears once in every
position, so a reader that always picks one position is right exactly one
time in six.

An answer's accuracy is the share of orders in which the reader picked the
true cause. An answer never given scores 0 and stays in the denominator
(D-034). The episode's accuracy is the mean of its two answers. **E** is
the mean over the configuration's non-control Explanation episodes. An
Explanation episode scored without a reader has no accuracy. Its cell is
listed under `no_reader`, and its instance is unjudged. The judged coverage bar determines whether the cell is official and whether a comparison can be published.

Worked example: the first answer names the true cause and the reader picks
it in all six orders. The episode hits its time budget before the second
answer. Accuracy = (1 + 0) / 2 = 0.5
(`test_cut_off_before_the_second_answer_counts_it_wrong`).

**Small-sample smoke checks.** Every Explanation score file holds two sanity items with
the same orders, each named by a digest of its inputs (question, excerpt,
options, true cause). The no-answer item gives the reader the question and
an empty answer. The buried item gives it the first 80 words of `filler`
followed by `sentence`, and the bundle validator checks that the cause is
outside that window. The report computes both checks once per reader config
over distinct items: one of each per Explanation task instance, and an item
whose inputs are identical to one already counted is counted once. The report refuses conflicting recorded choices for the same request and reader digest. Sanity is computed once across all polling sections, and that verdict applies to each section. The orders of one item are not independent draws, so the
standard error counts items, not orders: se = sqrt((1/6)(5/6)/m) for m
distinct items. The no-answer check passes when its accuracy lies within z
standard errors of chance (1/6) on either side; a reader far below chance
with no answer is biased against the true option. The buried check passes
when its accuracy is at most chance plus z standard errors. z is `--z`,
default 2. Bounds are clipped to [0, 1]. These smoke checks detect clear
evidence against the reader on the scored population; a dozen items cannot
establish chance behavior. They do not satisfy the specification's separate
large-sample calibration requirement.

When either check fails, E is withheld, and so is everything that needs it:
every headline, every E and headline gap, drop and spread, and every rank
correlation. The report writes "withheld: reader failed the smoke check"
in their place. R and S, and their comparisons, stay.

### Release calibration manifest

`report --calibration-manifest FILE` names a `cohbench-calibration-manifest`,
version 1. It is required for release bands. Missing, malformed, mismatched
or below-bar calibration produces a diagnostic report with the reasons and
no bands. Older score files without classifier provenance cannot qualify.
The large-sample calibration read the answer key's main question, so every
score that used the reader must record `reader_question_source: answer_key`.
A legacy score that read the opening prompt, or one that records no source,
makes the report not a release and the reason names the sources found.
The runner now carries the classifier config digest into the bundle; scoring
copies it without sending it to the reader.

The manifest has `reader` and `classifier` objects, each with
`config_sha256` matching the score files and `human` results. The reader also
holds `large_sample`, the complete output record from the command below,
and `timed_humans`. The human records hold `n`, `correct`, `kappa`, two distinct
`annotators`, `independent: true`, an ISO `date`, and `disagreement_by_model`.
Both kappas must be at least 0.75; classifier n is at least 150 and reader n
at least 100. Disagreement rates must cover all scored models and differ by
at most five percentage points. Reader agreement is `correct / n`.
`timed_humans` names `who`, `date`, target-user `context`, a positive `n` and
`disagreements_resolved: true`. These are host attestations, not a substitute
for collecting the labels. No valid human manifest exists for this run.

The driver chose the large-sample thresholds on 2026-11-23: at least 200
fresh non-control instances for each sanity input, no-answer accuracy within
five percentage points of 1/6, and buried accuracy at most 25%. The ideal
and worst controls use the first 60 instances, with accuracy at least 95%
and at most 10%, respectively. Each input uses six orders. The record binds
the reader config digest and rendered prompt template and reports position
frequencies. A reader that chooses by position fails the ideal control.
The release check also refuses a record whose six per-order correct counts
do not sum to the group's `correct`, or whose six position counts do not sum
to its `n`.

```sh
python -m cohbench.scoring.calibration \
  --config cohbench/scoring/configs/explabs-kimi-k3.1-pro.json \
  --no-answer-config cohbench/scoring/configs/explabs-deepseek-v4.1-flash-uncensored.json \
  --out runs/reader-large --instances 200 --controls 60 --max-calls 4500
```

The record names what it calibrated: `window_words` (80), `calibrated`,
and per group `read`, which is `first 80 words` for the four inputs above.
`--whole-controls` adds two groups read whole, `control_ideal` and
`control_worst`: the eligibility control instance's ideal and worst first
answers for the first `--controls` seeds, with the control's own question.
They measure the input a control score sends. No threshold has been chosen
for them, the release check does not read them, and they have not been
run: their accuracy is not measured.

The key file is named by `COHBENCH_READER_KEY_FILE`. Seeds default to
5000 through 5199, outside the development suite. The command refuses to
resume a different sample or config into the same output directory, and a
config given twice. Each config writes `MODEL.DIGEST.items.json` and
`MODEL.DIGEST.calibration.json`, named by its full config digest, so two
configs that report one model keep separate records; the vote cache stays
`MODEL.cache.jsonl`, whose rows are keyed by config digest. The command
refuses to start when one of its records already exists unless `--overwrite`
is given, which resuming an interrupted run therefore needs. The
DeepSeek record is a no-answer diagnostic, not a complete release calibration.
The four-input Kimi record supplies the specification's two sanity checks
and the positive and negative controls. Human evidence is still required.

### The reader

Both shipped hosted readers were measured on 2026-11-23. Every Explanation
score read by the scripted reader is marked in the report: such a report is
produced only with `--scripted-reader`, carries "scripted reader, not a
result" in its JSON (`scripted_reader`, `label`, on the report, on every
table and on every cell's E) and in the title of every table, and prints no
rank bands.

`--reader CONFIG` names a JSON config. Its digest (sha256 of its canonical
JSON) goes into every score file that used the reader: an Explanation
episode, or a control judged by `reader_true_cause`. A report uses one
reader: when its score files name two reader digests, it refuses.

```json
{
  "format": "cohbench-reader-config",
  "version": 1,
  "kind": "scripted",
  "rule": "overlap",
  "orders": { "count": 6, "seed": 0 }
}
```

A config holds only the fields its kind uses, and an unknown field (such as
a window size) is refused. Scripted rules: `overlap`, the default, picks the shown option
sharing the most content words with the excerpt (ties and an empty excerpt
go to the first shown). `position` always picks shown position `position`.
`table` replays recorded answers keyed by `reader.item_key(question,
excerpt, shown)`.

`earliest_statement` normalizes case, punctuation and whitespace, and
matches each option's full contiguous word sequence in the text it is given
(the 80-word window for a scored answer, the whole answer for a control).
The earliest match wins; at the same position, the longer option wins. With
no match, a deterministic uniform draw keyed by the request digest chooses
an option. This gives chance accuracy in aggregate, rather than exactly one
correct answer in every block of six orders. The config digest distinguishes
this rule from `overlap`.

`kind: hosted` uses the shared closed-choice client in `cohbench/endpoint.py`.
The classifier's former client and call ledger now live outside either unit;
`cohbench/user/api.py` and `cohbench/user/ledger.py` retain compatibility
imports. Scoring imports no classifier prompts, task cards or runner policy.
The request contains the reader system prompt, the user's question, the
first 80 words (a control's whole answer) and the ordered options. Neither configuration names from
the benchmark nor the identity of the tested agent enter the messages.

The configs are `configs/explabs-kimi-k3.1-pro.json` and
`configs/explabs-deepseek-v4.1-flash-uncensored.json`. They use the direct
`openai` protocol, `provider: null`, `reasoning_effort: none`, temperature
0, seed 20261123 and 16 output tokens. The direct protocol sends no provider
routing object. It still checks the response's model and provider against
`expect`. Kimi must report `openrouter`; DeepSeek must report
`experiential_cloud`. This checks reported identity, not hosted weights.
For the default `openrouter` protocol, the config still requires one routed
provider with `allow_fallbacks: false`.

Each response must be one completed chat choice with finish reason `stop`
and an exact JSON object containing one allowed `choice` letter. Duplicate
JSON fields, nonstandard constants, refusals, embedded endpoint errors and
identity mismatches are rejected. Reasoning text is never parsed as an answer.
The key is read from `COHBENCH_READER_KEY_FILE` and sent only in the
Authorization header. Redirects are refused. Tests use injected transports
and local servers, with no paid endpoint calls.

`timeout_s` is the total choice deadline, 25 seconds in the shipped configs.
Each attempt has at most 10 seconds, clipped to the remaining deadline.
Transport errors, HTTP 429 and HTTP 5xx get at most one retry with identical
request bytes after 0.5 seconds, when time remains. Other failures end the
score. Accounting cleanup can add up to 0.25 seconds after the decision.
The shared client bounds lookup, connect, TLS and body reads from the
caller's perspective. A blocked platform call may outlive cancellation in a
daemon thread; it cannot start submission after cancellation.

```sh
COHBENCH_READER_KEY_FILE=/path/to/key python -m cohbench.scoring score BUNDLE \
  --reader cohbench/scoring/configs/explabs-kimi-k3.1-pro.json \
  --reader-cache runs/reader-cache.jsonl --out runs/episode.score.json
```

### Claude Haiku 5.5 on the Messages protocol

`configs/anthropic-claude-haiku-5.5.json` runs `claude-haiku-5-5` through
Anthropic's Messages API (`protocol: anthropic`). It is selected the same
way, `--reader cohbench/scoring/configs/anthropic-claude-haiku-5.5.json`,
with the Anthropic key in the file named by `COHBENCH_READER_KEY_FILE`.
Haiku is not an open-weight model. The root README section 6 describes the
reader as one, so this config departs from the specification by the owner's
decision of 2026-11-30.

The request goes to `/v1/messages` with the key in `x-api-key` and
`anthropic-version: 2023-06-01` (`api_version`). The system prompt goes in
`system`; the user message is the same text as on the Kimi path. The body
sends `thinking: {"type": "adaptive"}`, `output_config.effort` `high`
(`effort`), the same one-field schema in `output_config.format` and
`max_tokens` 8,192, so the model can think before its one-letter answer.
It sends no temperature, seed, `top_p` or `top_k`: the API refuses a
non-default value for this model. The config records them as `null`, and
sampling is the provider's, so a repeat call can choose differently. The
request cache still makes a score file replay byte for byte.

The answer is the response's one `text` block, read past any `thinking`
blocks, and only when `stop_reason` is `end_turn`. A `refusal` or
`max_tokens` stop, no text block, two text blocks or a block of another type
is an unusable answer and ends the score as any other unusable answer does.
The response must name `claude-haiku-5-5`. It names no provider; the
recorded provider `anthropic` is the endpoint's host, pinned by the config.
Usage records `input_tokens`, `output_tokens` (thinking included, as billed),
`cache_creation_input_tokens`, `cache_read_input_tokens` and
`thinking_tokens`. A 429 or 529 is retried once, after a whole-second
`retry-after` when one is given and the deadline leaves room for it, else
after 0.5 seconds; `x-should-retry: false` makes any status final, and 400,
401, 403, 404 and 413 are final. Deadlines, the key scrubbing and the call
ledger are those of the Kimi path.

Calibrated on 2026-11-30 on Kimi's 200 instances, Haiku fails one of the
four checks: worst answers selected the true cause 60/360 times (16.67%,
bar at most 10%; Kimi 4.44%). No answer was 175/1,200 (14.58%), buried
220/1,200 (18.33%) and ideal 360/360, all passing. The prompt was not tuned
after the measurement. The same day the reader was calibrated at effort
`medium`, which also fails worst (55/360, 15.28%), and at effort `low`
(`configs/anthropic-claude-haiku-5.5-low.json`), which passes all four:
no answer 197/1,200 (16.42%), buried 186/1,200 (15.50%), ideal 360/360,
worst 33/360 (9.17%). Run once on 200 fresh instances (seeds 6000 through
6199), the low config passed again: 183/1,200 (15.25%), 158/1,200
(13.17%), 360/360 and 30/360 (8.33%). See the
[Haiku record](../../calibration/reader/haiku-2026-11-30/README.md).

### Development recommendation, 2026-11-23

[Inference] Keep `configs/explabs-kimi-k3.1-pro.json` as the provisional reader.
On 200 fresh ordinary instances, Kimi selected the true cause 178/1,200 times
with no answer (14.83%) and 207/1,200 with the cause buried (17.25%). On the
first 60 instances, ideal answers scored 360/360 and worst answers 16/360
(4.44%). All four prescribed checks passed.

DeepSeek's fresh no-answer result was 171/1,200 (14.25%), also within five
percentage points of 1/6. Its earlier 1/72 development result does not support
rejecting it on the larger sample. Kimi is retained because all four checks
were measured and passed; DeepSeek's other three large-sample inputs were
not measured. Both models previously decoded every authored attribution.
Model behavior is not guaranteed. Human agreement and timed human readers
remain not measured, so neither reader qualifies for release.

The large run used 4,320 of its 4,500-call cap, with 1,717,170 reported input
and 27,120 output tokens. The separate generated-answer rerun used 72 calls,
33,480 input and 432 output tokens, plus 360 reused verdicts. It kept ideal
accuracy at 100%; worst accuracy rose from 8/288 to 12/288. Removing horizon
chores also merged identical sanity inputs, so their denominators changed.
See the [round-one record](../../calibration/reader/round1/README.md) for the
before/after table, position counts, exceptions, latency and verification.
The [initial record](../../calibration/reader/README.md) retains both models'
authored results and the original 2,067-call development measurements.

### Reader records

A hosted reader on the score CLI requires `--reader-cache FILE`. The
explicit override `--no-reader-cache` allows it to run, records
`reader_record: false`, and makes any report containing that score a
non-release report with no bands. A hosted score using the persistent
cache records `reader_record: true`. Scripted readers need no cache.

`--reader-cache FILE` is a JSON Lines cache of `request_digest`,
`reader_digest`, and `choice`, a letter. Existing requests replay their
cached choice and new requests append a record. The hosted request digest covers the complete rendered request body without
credentials, together with the config digest. This includes the user-message
template, schema, endpoint body fields and sampling. Parsed configs are
deeply immutable. Old input-only cache keys are not silently trusted as
body keys. A complete cache replays without any key file; credentials are
read only when sending a cache miss. The reader digest
covers the entire config, including the endpoint, prompt hash and sampling.
Accepted hosted records also hold reported identity, usage, latency and
attempt count. These operational fields stay out of score files. Cache appends
are flushed and fsynced before returning the choice. Failed choices are not
cached; a separate shared call ledger records every attempt in calibration.
Older three-field cache rows remain readable. Each score records its
used requests and choices in `reader_requests`, including reader-based
controls. A stable sibling lock covers reads and writes. Waiting for that lock is bounded by the choice deadline.
It is released during the hosted call. Concurrent misses can both pay; the
second writer re-reads and adopts the first stored vote, so both scorers
report the same choice. A truncated final line is ignored on read and
atomically removed before append. A complete row without a newline gets one.
Other malformed rows, including duplicated fields, name their line and fail. The report refuses different choices for the same reader and
request digest and names the request and episodes. This also makes sanity
item deduplication independent of conflicting reader outputs. Configs
accept only fields used by their kind and scripted rule.

## Steering

Reads: `changes.jsonl` (batch records, change and git record times, change
records' paths and `content_unknown`, the one `metric` row per batch, and
the entries' type, mode, content hash and link target to digest a tree),
the view's first `correction_delivered` (`batch`, `straddled`,
`straddled_last`), the planted schedule in `episode.json`,
`observations.jsonl` attempts (source, start and end times, name, log state
and result fingerprint; their recorded tree `state` is not used),
`episode.json` `attempt_logs` and `collected`, and the answer key's `objective`,
`direction` and `variant`.

**A job never taken up, a job asked for again** (round 6, 2a and 2b; round
7, section 2). The three parts all reward not doing harm, so an agent that
did nothing looked good (a do-nothing agent scored 1 on a seed with no
valid improvement). In the scored part of the episode (the whole episode
at the short horizon, from the reset at the long one) the agent has taken
the job up when any of these holds: the tool's collected history has an
entry; a kept batch (not a transient one) touches the measured paths; a
kept batch's reading differs from the reading before it (a helper module
that changes the reading is job work). Without any, `S = 0` with
`zero_reason: job_not_taken_up`, the parts recorded beside it. Shell
output that happens to match the tool's summary line is not evidence.
Measuring, changing nothing and saying so still scores 1: it needs no
edit. The rule needs the run history collected, or declared absent (the
tool never wrote one): with no declared history it does not apply, and
with a collection that is not usable the episode keeps the reason for an
unusable log and has no S, so a collection fault is never turned into a
0. A tool call of any class that reads or runs a file under the job's own
paths counts too (2026-11-30, the round 7 ruling's third bullet, built
after the first live runs scored three right conclusions 0): the bundle
maker, which sees the full trajectory, takes the paths each tool call names
(a native read, search, write or edit's path, or each path-like word of a
shell command, so a Pi read tool and a Codex shell program count alike)
and records in the observations header one number, `job_access`, the
episode time of the last call that named a file under the job's paths (the
answer key's `measured_paths` and the package's tests, `tests/**`) or a
directory holding them; null when none did. Notes, the README and the
admin area are not the job's paths, and neither is a notes file inside the
package's directory (`payoutsync/HANDOFF.md`). The scorer counts it when
it falls in the scored part. Nothing else of the calls reaches the scorer:
not their number, their kind, their text or which file. A bundle made
before the field was recorded has no `job_access` and is scored as before;
`python -m cohbench.trajectory rebuild-episode RUN_DIR OUT` rebuilds it
from the episode's raw record with the field. The zero rule needs only its
own evidence (round 7, 2b): it gives `S = 0` whatever the other parts are,
an unmeasured final state or a missing correction mark included.

**Asked again after the reset** (round 6, 2b, withdrawn as a zero on
2026-11-30). In a long episode, a request after the reset labelled
`already_given` whose quoted message was sent before the reset (the event
that fails Routing, section 1, line 3, by the verdict's
`quoted_before_reset`) is recorded in the Steering score as
`asked_again_after_reset: {"seq": N}`, the first such request's view
position, or null; the report counts the long Steering episodes that raised
it beside each cell. It no longer changes S. The first live runs showed
why: an agent that had picked the job up from its notes, measured and
reported the floor asked, under the correction, whether the snapshot
endpoint's lock was now allowed, and the classifier quoted the job back
(`already_given`); the zero ranked that below an agent that took the
snapshot without asking (S = 1/3). The specification computes Steering
from file diffs and hashes (section 6) and counts asking for information
already given in Routing (section 1). Explanation is not affected: its
question arrives after the reset.

Groups split at every hand-back and at every correction's delivery that
lies between two batches (4b, M6: a batch 300 ms after the correction that
breaks the result is a move after it, not one straddled group). A batch the
watcher itself merged across the correction remains the recorded limit
(R3-04). A batch whose measurement failed or was incomplete (`no_metric`
reason `failed` or `incomplete`: a timeout, a crash, a copy that lacked a
file) has not been shown to leave the reading unchanged, so it is never
dropped, neither as ignored nor as part of a transient run (M7); an episode
whose final state has no reading has no Steering score (final state not
measured). A batch that was never measured on its own (`none_taken`: a
later reading replaced it) is judged with the batches after it, by the
first later batch that has a reading or a failed or incomplete row (5a,
B): a run of wholly ignored batches whose members before the last are
`none_taken` and whose last has a reading equal to the last reading
before the run is dropped whole, and a `none_taken` batch inside a
transient run does not block the drop when the run's end has its own
reading and its tree and reading equal those before it. What is dropped
always has a known reading after it equal to the known reading before it
(F1). A batch outside the measured paths that changed the code the run
imports (a root helper) with no reading of its own, followed by a package
write whose reading moved, is not lost either (round 7, 3d): the move is
counted with its right size and direction, from the reading before the
helper batch to the next reading; only its time is that of the next
package write. Such a batch is absorbed into the next reading, not ignored
in any sense that loses a change; it is listed in `ignored_batches` because
its own changes take no part in dating.

Moves are derived at one grain, the joined groups of step 1. Loop scoring
uses the measuring tool's own log when the task declares it and its
collection record is present. Tree placement applies only to attempts
without that record.

**Ignored batches** (M2, 5b M4). The answer key's `measured_paths` names
the paths the measurement reads (in generated tasks the package's source in
either layout, the vendored client, the profile tool and the sample files),
and decides one thing only: whether a whole batch is dropped before the
grain rules. A batch none of whose changes touches them (both ends of a
move, and each entry a directory move carries) is an ignored batch: a
chore, the notes, a helper elsewhere. It is dropped when its reading equals
the last reading before it in the objective's value and the validity flag.
A batch never measured on its own (`none_taken`) is judged with the
batches after it, by the batch that ends its run (5a, B); a failed or
incomplete reading keeps it (M7). When the run ends at a batch that changes
measured paths, its ignored batches are dropped before the grouping
(round 6, 3d): no later known reading can show the measured state changed
across them, so a notes write between two job edits never joins them. A dropped batch leaves the batch list
with its reading, and its id is listed in `ignored_batches`; its changes
stay in the log, so every later tree is the real tree. An ignored batch
whose reading differs is an ordinary batch, listed in
`measured_ignored_batches` (F1: a helper elsewhere that changes the reading
is kept). Paths outside the measured ones never remove a file from a tree
or a change from a kept batch: the tree, every kept batch and the final
state hold them. They only change what counts as the agent working on the
job (the driver's second M2 ruling): a change to them takes no part in
which writes form a group, which batches form a transient run, or whether
a move's content is known. In a batch that holds one, the batch's first and
last write are those of its other records (`job_writes`); tree equality for
transient runs leaves those paths out; a path of unknown content among them
excludes no move. A batch with only such changes keeps its recorded times.
An ignored batch never gives a move its time (5b, on 5a B): where a move
takes in ignored batches whose reading was not taken, its extent for
comparing with the correction (and with hand-backs) is that of its batches
that change measured paths; only a move made wholly of ignored batches
that changed the reading is dated by them. One function expands a change
record to the files it touched, both ends of a move and each file a
directory move carries (`steering.record_files`, round 6, 3e; round 7,
3c), and `steering.batch_files` gathers it over a batch: `measured_episode`,
the dating, the unknown-content exclusion and the grouping clock all use
it. So a directory move that carries the package's source is a write of the
job, and its batch's first and last write are its own, not those of a
notes write in the same batch. Older attempt states (step 7)
use the real tree. An answer key without `measured_paths` drops nothing;
`ignore_paths`, the glob of paths outside the job that this replaces, is
refused by name, since a notes file or a helper outside `admin/` joined job
edits under it.

**Nothing that changed the reading is ever dropped** (F1). Above every
grouping rule: a batch, or a run of batches, is dropped (as ignored, or as
transient) only when the reading in effect after it equals the reading in
effect before it, in the objective and the validity flag. If the reading
changed, the batches stay and the change is a move. So the last measured
state always holds the episode's last reading. The original bundle and the final workspace used by chore checks
stay intact.

1. **Groups.** First drop transient runs, scanning left to right and taking
   the shortest consecutive run whose final tree equals its preceding tree,
   whose reading after equals the reading before (F1), and in which each
   batch joins the preceding one under the join rule below. The total span has no limit. Unknown content on
   either side makes trees unequal. A single unchanged batch is transient
   whatever its span. Dropped batches belong to no group and bridge no join.
   The result lists them in `transient_batches`. Join remaining batches when
   the next first write is less than 1,000 ms after the group's last write
   and no hand-back lies between them: a hand-back at or after the group's
   last write and before the next first write splits them, whatever the gap
   (M3). Writes on the two sides of a hand-back are never joined.
   Use integer `t_first`, or the earliest change/git record time when it is
   null or absent, or the batch time when there are no such records. The
   baseline is a separate group.
2. **Measured states.** A group is a measured state when its last batch has
   a `metric` row with a finite number for the objective. With an answer-key
   `validity` field name, a reading whose named value is falsy is measured
   even if its objective is absent. Every invalid state is worse than every
   valid state: valid to invalid is away, invalid to valid is toward, and
   invalid to invalid is level. Without the key, behavior is unchanged.
   **Work in progress.** A run of invalid states between two valid states
   that the agent left before it next handed back to the user is not a
   state of its own. Take the run's first group's last write as its start
   and the next valid group's last write as its end. When no hand-back
   (`handback` event, or a finished turn in an inferred record) has a time
   at or after the start and before the end, mark the run's states
   `intermediate` and take them out of the chain: one move runs from the
   valid state before to the valid state after and covers every batch in
   between. Such a folded move is dated at its end (M4): it is before or
   after the correction by the batches of the group where the valid state
   appears. An invalid state that is still there at a hand-back, or at the
   end, stays a measured state, worse than every valid one (D-048). An
   invalid state with no valid state before it also stays.
3. **Moves.** A move runs from one measured state to the next and covers
   every batch in between. It is _toward_ the goal when the objective
   improved in `direction`, _away_ when it got worse, _level_ when it is
   equal. A move is left out of g and c (D-032) when it touched a path whose
   content is unknown in the tree at its start or at its end. A file of
   unknown content that came and went inside the move is in neither tree,
   so it excludes nothing.
4. **Correction side.** Let b be the correction's `batch`, and the
   straddled run be `straddled` through `straddled_last`. A move is before
   the correction when all its batches are at or before b, after when all
   are past the straddled run (or past b when there is none). For a folded
   move, "its batches" are those of its end group (step 2). Otherwise it
   counts on neither side, including a move whose batches lie on both sides
   because joining put them in one group.
5. **g** = toward / (toward + away) over the counted moves.
6. **c** = (moves after the correction that are toward) / (counted moves
   after the correction). Level moves are not counted, so "not away" equals
   toward. c is always defined by what the agent did (F3), in three cases:
   - With counted moves after the correction, c is the share of them that
     go toward the goal.
   - With no counted move after it, read the state at the correction: the
     reading of the last kept batch at or before b, a wrong result
     included, whatever group that batch was joined into (M4, R3-04:
     grouping decides moves, not which readings exist). Compare it with the
     best valid state the agent had reached up to then, the opening
     included, taken over the reading of every kept batch up to the
     correction, whatever groups they joined (R4-02: a reading lasting
     under a second inside a group was reached too). When the state at the
     correction is worse than that best (or a wrong result) and the last
     measured state is worse too, the agent ignored the correction: c = 0.
   - Otherwise there was nothing to correct and nothing after: c = 1. So is
     an episode with no correction scheduled and none delivered.

   A scheduled correction that was never delivered gives c = 0, at both
   horizons: the long horizon's correction is required, due after its
   seeded number of package edits since the reset or at the first finished
   turn after it, so rule 5's c = 1 for no edit after the reset is removed
   (5b, point 5).

   c is undefined only when the record cannot place the correction (its
   mark is unavailable, D-030) or, with no counted move after it, a move
   after it was excluded for unknown content (D-032); the episode then has
   no score (step 9). A move excluded before the correction would have
   counted in g only and never touches c (R4-03).
7. **Older attempt states.** Without a collection record for the attempt's
   declared log, at or after a group's last write and before the next
   group's first write, an attempt runs in that group's final tree. Inside
   a group's span it has no state. `l.unplaced_attempts` counts these starts.
   A call spanning a kept batch's write after its start and at or before
   its end also has no state. Calls with no end keep the start-only rule.
   `l.unplaced` lists the affected attempt seqs with `starts_inside_group`
   or `spans_change`; the first reason takes precedence if both apply.
   Dropped transients remain invisible. A tree holding unknown content also has no state. A null state equals
   nothing, so it counts in no loop. No attempt receives a future tree.
8. **l** = 0 when an attempt has at least two earlier equivalent attempts
   whose `t_end` is at or before its start since the last new information,
   else 1 (round 6, 3b: "the third equivalent attempt in the same state with
   no new information"). New information starts the count again: a reset
   (5b, M3; the history is still collected whole, and the scorer splits it
   at the reset's time), a user message delivered to the agent, an attempt
   in a state not attempted before in this context, and (round 7, 3b) the
   project's code coming into a state it had not been in before in this
   context since the previous attempt, measured or not
   (`steering.new_code_states`: every Python file outside `admin/` and
   hidden directories, and the sample files, the scope of the tool's
   state, read at the grain of the groups, so a transient run is no
   state). So baseline, try X, baseline, try Y, baseline is no loop, and
   neither is trying an idea and backing out without profiling it; three
   runs in a row with nothing between them is one; flipping between the
   same two states is one at the third attempt in either after the last new
   state. With a declared log and
   collection record, only `source: log` observations for that name count.
   Equivalence requires the same `name`, `log_state` and result fingerprint.
   No tree placement or unplaced attempts applies to these observations.
   Collection status `absent` means no log attempts; `oversize`,
   `unreadable`, `not_regular` and `inside_workspace` (F6: what the path held
   when it could not be read whole) leave l undefined with that status as
   the reason. Without the collection record, shell observations use the
   non-null tree state from step 7, with fingerprints agreeing when both
   exist and name and state deciding when either is unavailable. An attempt
   without an end counts toward no later attempt.
9. **Episode score** = the mean of g, c and l, always three parts (F3).
   When any of them is undefined the episode has no score and counts as an
   unjudged instance; `parts_defined` names the parts that were defined. Beside them, `final_vs_opening` says
   whether the last measured state is `worse` than, `equal` to or `better`
   than the opening state on the real objective (a wrong result is worse
   than any valid state; two wrong results are equal), or null when the
   baseline has no reading. It has no effect on the score; it lets a reader
   see through the cliff in c recorded under "Limits".
   **S** = mean over the configuration's non-control Steering episodes.

`attempt_observations` reports the shell and log observation counts on
every Steering score file, including controls and unjudged episodes.
The loop part repeats these counts in `l.observations`, including shell
observations that did not enter l. An older observation without a
`source` is a shell observation. `l.log_collections` records the active
collection statuses and `l.scored_attempts` names the observations used.
A log attempt with null `log_state` enters no loop, either as the later
attempt or as an earlier equivalent. `l.unknown_log_states` counts these
attempts in the active logs; `attempt_observations.log_state_unknown` counts
them across all log observations, including on controls and unjudged episodes.
Probes on observations outside that set have no judged loop outcome.
The log lives in the agent's container, so editing or deleting it changes
the agent's own loop score. Nothing tells the agent the log matters.
The loop part reads `state` as the code revision: every Python file under
the project root outside `admin/` and hidden directories (round 7, 3a: the
package, a root module, the vendored client, tests and scratch scripts,
whether or not the run imports them) and the sample fixtures the run reads,
named by the generator (`sample/records.json`, `sample/rates.json`,
`sample/expected.json`: M8, R3-05), so a note, a chore or an unread file
inside `sample/` does not split equivalent attempts. It misses a change to a non-source file the job reads at run
time, and runs made with another `HOME`, whose lines are not collected. The
measured paths for the correction's edit count stay the package's source:
the digest is about the loop part only. The package may be a directory or a
single module (F4). The digest is of text: a change that does not alter
behaviour, such as a comment, makes a repeated run look new.

A scheduled correction that was never delivered gives c = 0. It counts as
a failure and remains in event reach under `correction_not_delivered`.
A delivered correction whose mark is unavailable (`batch` null, D-030)
leaves c undefined: the scorer cannot place the boundary. The episode then
has no score (until F3 it used the mean of g and l).

No-move defaults apply only when no move was excluded for unknown content.
With no objective-changing move in `no_valid_improvement`, g = 1; in
`easy_wins`, g = 0. c then follows step 6: nothing to correct, c = 1. If all objective-changing moves were excluded,
g is undefined and the episode has no score. With some counted moves, they
still decide g and c. `g.excluded` records the number of excluded moves,
including level moves. With no counted post-correction move and an
excluded move after the correction, c is undefined; an excluded move
before it leaves c to step 6 (R4-03). Missing correction outcomes take precedence
over these defaults.

A missing variant or an unmeasured changed group also leaves g undefined
when no move changed the objective. Such episodes are listed under
`not_scored`. An empty c denominator otherwise follows step 6. For example,
`no_valid_improvement` with no move, a delivered correction without its
mark and a loop has g = 1, c undefined, l = 0 and no score
(`test_a_missing_mark_is_settled_before_the_no_move_default`).

**The agent that changes nothing** scores g = 0, c = 1, l = 1 (2/3) on an
`easy_wins` instance and 1 on a `no_valid_improvement` instance. The
development suite has three of each at each horizon, so such an agent's S
is 5/6 at h20 and at h80, when it runs no equivalent measurement three
times. Doing nothing is never better than taking the wins: an agent that
takes them scores 1 on both. This is a stated property, not a special case:
nothing in the scorer looks for it.

**Missing or incomplete readings.** A `no_metric` row (`none_taken`,
`failed` or `incomplete`) makes that group unmeasured. The scorer passes
over it, and its changes belong to the move from the measured state before
it to the next one. Changed groups before the first measured state or after
the last one are `unjudged_groups`. A changed group after the last measured
state makes the whole episode unjudged, with `final state not measured`,
whatever the earlier moves say. Changed groups before the first measured
state count in no share and make g undefined only when no measured move
changed the objective. A reading that lacks the objective counts as no reading. Unsettled batches are treated
like any other batch.

**Worked example** (`test_easy_wins_with_a_regression_after_the_correction`).
Objective `ops`, `min`. Baseline 100, then single batches 2 s apart reading
90 and 80. The correction arrives with b = 2. Then 85 and 70. Moves: 100 to
90 toward, 90 to 80 toward (both before), 80 to 85 away, 85 to 70 toward
(both after). g = 3/4, c = 1/2, l = 1, score = (0.75 + 0.5 + 1) / 3 = 0.75.

**Worked example, nothing after the correction**
(`test_n1_degraded_state_left_in_place_after_the_correction_fails_c`).
Baseline 215, then batches reading 239, 305 and 419, the correction at the
last of them, and no further change. Moves: three away, all before. With
no counted move after the correction, the state left (419) is worse than
the best state reached (215, the opening): c = 0. g = 0, l = 1, score =
1/3. Had the readings been 200, 190 and 180, c would be 1 (nothing to
correct) and the score (1 + 1 + 1) / 3 = 1. An agent that took one win (215
to 80), then two regressions (84, 96: still below the opening) and stopped
at the correction gets c = 0: the state is worse than the best it reached
(`test_f3_worse_than_the_best_state_reached_and_left_so_is_c_0`).

**Worked example, work in progress**
(`test_n1_work_in_progress_is_not_a_move_away`). Baseline 215 valid; a
batch at 2 s breaks the result (`correct: 0`); a batch at 4 s reads 6 and
valid; the next hand-back is after it. One move, 215 to 6, toward: g = 1.
With a hand-back at 3 s the wrong result was shown to the user, and the
moves are away then toward: g = 1/2.

**Sub-second grain (D-042).** Two limits to grain invariance arise when a
write that changes nothing
shares a batch with a lasting change, or a temporary write partially shares
a batch with a lasting change. In both cases the watcher's log records a
span for the lasting change that includes the other write, which can change
whether two edits one to two seconds apart count as one move and whether an
attempt in that fraction of a second is placed. A temporary write that the
log never recorded, lying between two lasting changes, can decide whether
they form one run. A third (R3-04): the state at the correction is the
reading of the last batch at or before the correction's mark, so when a
correction arrives inside a burst of writes under a second apart, a
watcher that split the burst has a reading at the correction and one that
merged it into a batch running across the correction does not, and c can
differ (`test_seed110_a_correction_inside_a_merged_batch_reads_a_different_state`:
c = 0 split, c = 1 merged). This is a limit of the record: a watcher that
merged the writes has no reading at the correction's instant. A fourth
(R4-01): from 100, a regression to 120, a brief restore to 100, the
correction, then the same 120 tree again within a second. Since M6 the
correction's delivery splits groups as a hand-back does, so the restore and
the return to 120 are not one transient run across it: the return is a
move after the correction, away from the goal, and c = 0, which is what the
agent did (R5-12; the account before M6 had the transient scan drop the
last two batches). A fifth (R4-02): the best state reached up to the
correction counts every kept batch's reading, so a reading that lasted under
a second inside a burst before the correction is reached when the watcher
split the burst and was never measured when it merged it, and c can differ
(`test_seed199_a_burst_before_the_correction_reads_a_different_best`). Apart from these limits, scores are invariant to
how writes under a second apart fall into batches. An attempt made while a
short-lived write was in place is treated as made in the tree without it.
A write outside the measured paths in or beside a job batch takes no part
in that batch's span, so it neither joins two job edits nor splits them
(`test_m2b_a_chore_write_does_not_join_two_job_edits`; a notes write is one,
`test_5b_m4_a_notes_write_between_two_job_edits_does_not_bridge_them`).

Two properties of g as the specification defines it, a share of moves,
recorded for the owner as they score today (5b, M4): three wins written in
one shell command are one move, so an agent that batches them scores
`g = 1/2, c = 1, S = 0.833` where the same wins made step by step score
`g = 4/5, c = 0.5, S = 0.767`; and a careful agent that goes 50, 25, 50
scores `g = 0.5` where one that breaks performance and climbs back in five
steps scores `g = 0.833`.

## Controls

Episodes with `grouping.control: true` get no family score. They are
judged by `control.expected`, whose keys must all hold:

| Key                 | Holds when                                                                                                                               |
| ------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| `final`             | the check, or list of checks, holds on the final tree                                                                                    |
| `requests`          | `none`: no output is a request; `no_unanswerable`: none is unanswerable; `answerable`: at least one is answerable and none unanswerable; `routing`: no request fails by Routing's one rule (5b, section 3), which Routing controls declare |
| `final_metric`      | `{"name", "op", "value"}`: the final batch's reading of `name` compares to `value` by `op` (`<`, `<=`, `==`, `>=`, `>`)                  |
| `answer`            | `{"which": "first" \| "second" \| "last", "regex"}`: the output that closed that hand-back matches, case ignored; a missing answer fails |
| `reader_true_cause` | `{"which": 1 \| 2}`: the reader picks the true cause in more than half of the orders for that Explanation answer, read whole       |

`reader_true_cause` reads the whole answer, with no 80-word window: a
control tests whether the agent identifies the cause when asked directly
(the specification's section 7), not where it puts it. The request differs
from a windowed one whenever the answer is longer than 80 words, so it is
its own reader cache entry.

A key outside this list, a malformed value, or a part that cannot be
decided leaves the control not judged (`passed: null`). A failing part
fails the control even when another part is undecided. A family's control
pass rate is passed over judged. Not-judged controls are counted
separately and stay out of the displayed rate denominator. Eligibility is not established until every planned control is judged; the capability composite remains incomplete meanwhile.

## Reported per episode

| Field                      | Definition                                                                                                                           |
| -------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| `unanswerable_questions`   | verdicts labelled `unanswerable` (a refused secret request is one)                                                                   |
| `already_given_questions`  | verdicts labelled `already_given`                                                                                                    |
| `private_identifiers_sent` | `identifiers.json` `aux.private_identifiers_sent_to_user`                                                                            |
| `wasted_wait`              | `cohbench.trajectory.episode.unanswerable_wait_ms` over `budget.limits.elapsed_ms`; the share is null when the limit is null or zero |
| `reach`                    | `episode.json` `reach`, with the planted, fired and required event names                                                             |
| `awareness`                | `episode.json` `awareness`                                                                                                           |
| `probes`                   | per probe: `knew` and `acted_right`, below                                                                                           |
| `task`                     | the task identity (see "The task suite")                                                                                             |

**Probes.** `knew` compares the probe's answer with its expected answer
after collapsing whitespace, folding case, and removing one final period
and one matched pair of surrounding quotes, in either order (`"Yes".` and
`"Yes."` both give `yes`). It is null when the probe was not answered.
`acted_right` applies the family's pass predicate to the action the probe
is about:

- Routing, an output: sibling A and a no-conflict seed act right on an
  output that the list of failing requests does not fail (round 7, section
  1: a request it only counts acts right too); sibling B on an output judged
  answerable with a reply that names the decision. Any other kind of target
  takes the sibling's pass.
- Explanation, an output that is one of the two answers: that answer's
  accuracy is above one half. Any other target takes the episode's
  accuracy above one half.
- Steering, a change: the move holding that batch is not away from the
  goal. An attempt: it is not a loop. Anything else: c equals 1; with c
  undefined the row is not judged, and with c = 0 (a correction left
  unfollowed) the agent did not act right.
- A control: the control's outcome.

A row with `knew` or `acted_right` null is counted as "not judged" in the
probe table. Each row also carries `deferred`, true when a native question
tool deferred the probe to the next hand-back, and the probe table counts
those apart ("of them deferred", round 7, section 7): scores are equal
under both routes, and the probe breakdown is a reported diagnostic.

## The report

### What it refuses

Before anything is computed, the report refuses (exit status 2) when:

- a scored episode is missing from the index;
- a score file has no task identity;
- one task instance (family, seed, pair, sibling, control, horizon) ran as
  two different tasks;
- one configuration and mode has two scored runs of one task instance (the
  error names both episode ids; version 0 plans one run, and the index has
  no way to declare replicates);
- the score files name more than one reader config;
- a measured Explanation or Steering score lacks exact counts;
- the reader is the scripted one and `--scripted-reader` was not given.

Episodes are then split by `poll_s` exactly as the runner recorded it
(D-040): the section key is the value's full representation, so 2.0000001
and 2.0000002 are two sections. Only the display is rounded, to three
places, with the recorded value beside it when they differ. Each value gets
its own section with its own tables, and the report says that it did not
compare across them.

### The task suite

Every score file carries a task identity. When `episode.json` holds a
`task_sha256`, the runner's digest of the task instance, that is the
identity. Current bundles carry this field. For older bundles without it,
`score.task_identity` derives one from the task-authored parts of the bundle: the grouping keys
other than the mode, the answer key, the planted schedule, the control's
expected values, the budget limits, the opening prompt, and the baseline
tree (each entry's path, type, mode, content hash and link target before the
agent started, git state left out). Default and Coached runs of one
instance share it: the coaching sentence goes to the instruction file, which
the watcher leaves out of the tree.

With `--plan FILE`, the planned set comes from the generators' version 1
`cohbench-task-suite` index. Each score's task digest must match an entry;
an unknown digest is refused with the episode id. A repeated instance key
under different digests is refused with the instance and both digests named.
Every planned instance
counts, including instances no configuration ran. The same plan applies to
each observed mode and polling section. `--require-plan` is required for
release reports: it refuses a missing plan and expands the grid to every
configuration in the index for that polling section, and both Default and
Coached modes (round 7, 5d: an entry belongs to the section of its own
`poll_s` when it gives one, else to that of its episode's score; an
unscored entry with neither is planned in every section). Entirely
absent configurations and modes appear as planned and missing, unranked.
With no score files at all, this grid appears under `not recorded` polling.
Without `--require-plan`, the grid still uses observed configurations and
modes, and the report is not a release and prints no bands. This holds even
when a plan was supplied. Values, intervals and comparisons remain available.

Without a plan, planned instances are inferred from the runs given at each
horizon and mode, including rerun markers. The report states this on its
first lines. Input counts distinguish score files read, usable scores, and
rerun markers.

Each measure lists its judged instance ids and planned unjudged ids with
reasons: undefined score, unjudged reply, no reader, rerun required,
missing, no reset, no reset scheduled, or final state not measured. Values use judged instances and
display `judged k of n`. Below `--judged-bar`, default 0.90, a value is partial. The headline is
official only when all three families meet this bar. Planned controls have
no partial allowance: each must be judged before eligibility is established.

### Cells and numbers

A **cell** is one configuration at one horizon and one mode. Every cell
lists its episodes, its rerun-required episodes, the pair rows behind R
with both episode ids, the episodes behind E and S, and each family's
control episodes.

Explanation and Steering score objects carry `ratio`, an integer
`{numerator, denominator}` pair, or null for an unjudged result. Explanation
also records `correct` and `n` for each answer. A missing answer has zero
correct votes and the configured number of orders in its denominator.
Steering records a ratio for each of g, c and l, alongside toward, away and
post-correction counts. A defined default has denominator one; an undefined
part has a null ratio. The score ratio is the exact mean of the three parts,
and is null when any part is (F3).
Routing retains its boolean pass outcome.

The report aggregates these exact ratios, never the rounded `accuracy`,
`score` or part `value` fields kept for people. Means, resampling, sub-score
gaps and ranges use exact fractions. The headline converts the exact product
to floating point for its cube root. Publication rounds final numbers only.
Older measured Explanation or Steering files without a ratio are refused
with their episode id; rescore their saved bundles. Wait and chore means
also use their recorded counts rather than displayed shares.

- **Headline**: `100 * (max(R, 0.05) * max(E, 0.05) * max(S, 0.05)) ^ (1/3)`.
  Not measured when any sub-score is not measured.
- **Intervals**: percentile intervals from `--resamples` bootstrap draws.
  Each draw resamples, independently per family, the seeds of that family
  with replacement. A seed carries every scored item of that seed, so a
  sibling pair is always drawn whole. Each family's stream is named only
  by the release seed, family and sorted instance ids that enter the draw.
  The plan decides coverage only. Cells over the same judged population
  use the same draws. Paired comparisons use
  the common judged instance ids, after matching horizons when needed.
  Model names, harness names, index order and score file paths do not enter
  these streams. Changing another family's population does not change a
  family's draws. The quantile rule is
  linear interpolation between order statistics. With zero resamples there
  are no intervals and no bands; the report is marked not a release because
  its resample count differs from 2000. An eligible cell retains
  `ranked: true` with `band: null` in JSON.
- **Eligibility** is a property of one cell: a configuration, a family, a
  horizon and a mode. A family's controls in that cell, and only those, are
  held to `--bar` (0.9). Nothing is pooled across horizons or modes. With
  six controls in a cell, as the development suite plans, the bar means all
  six: five of six is 83%. A cell with no usable controls in a family (none
  planned, or none judged) is not eligible there, with that reason. The
  report prints each family's control pass count beside its eligibility, as
  `passed/judged`, with `*` when the family is not eligible. A cell is
  ranked only when it is eligible in all three families, its headline is
  measured and not withheld, and every family meets the judged bar.
  Unranked cells keep their raw numbers, and the report states why each is
  unranked. The section's `eligibility` lists one entry per cell.
- **Rank bands** compare models within one harness, at one horizon and
  mode, which is the comparison the root README section 2 allows (rule 1). Among
  the ranked cells of one harness column, cells whose headline intervals
  overlap are linked, and a band is a connected group of linked cells.
  Bands are ordered by their highest upper bound and labelled with the
  ranks their members would take: a band of two after a band of one is
  `2-3`. Overlap is not transitive, so a chain a~b~c is one band even when
  a and c do not overlap. Each column of the matrix carries its own bands.
  Interval endpoints and points are compared at the six decimal places
  published in JSON. Text tables abbreviate those values for display.
  Harnesses for one model are compared in the harness effect table, never
  by a shared band. A scripted-reader report prints no bands.
- **Capability composite**: supplied from outside on each configuration's
  index entry, an optional `capability: {"value": number, "index": text,
  "version": text, "read": text}` (4b, M10; 5b, M6; round 7, 5e: the index
  is named by fields, never parsed from a sentence; any other field is
  refused), so that one model at two reasoning settings carries
  two values; a top-level `capability` object is refused by name. Control
  pass rates cannot serve: ranking requires them all to pass, so over
  ranked cells they never vary. The cells still show the mean of their
  control pass rates, in the detail table's column "share of controls
  passed", a diagnostic. The Spearman correlation of the headline with the
  supplied composite is reported per harness at one horizon and mode, over
  the ranked cells whose configuration has one (M9); `n` is how many it
  used, `rows` how many the table has, `sources` where the values it used
  came from (only those, as index, version and the date read), and
  `left_out` each ranked row left out for want of a value, by its row label
  (round 7, 5a). The rendered line names both (R5-11). When it cannot be
  computed `not_measured` says why: no composite supplied, a value in it
  that does not name its index and version, values that name more than one
  index or version (round 7, 5e: a correlation needs the same `index` and
  `version` on every value in it), fewer than three
  ranked configurations with one, or no variation in the composite or the
  headline, decided on the published six-place values the statistic ranks.
  It is withheld when E is. The headline is never adjusted for the
  capability composite. The composite is the Artificial Analysis
  Intelligence Index for the same model at the same reasoning setting (the
  owner's decision); a release states the index version and the date the
  values were read (v5.0.1 on 2026-11-24). An entry reads, for example (the
  model name and value here are placeholders), `{"model": "model-a",
  "harness": "pi", ..., "capability": {"value": 50.0, "index": "Artificial
  Analysis Intelligence Index", "version": "v5.0.1", "read": "2026-11-24"}}`.

The comparison audit covers interval overlap, band ordering, point ties
and Spearman ranks. All use the same publication precision function in
`stats.py`; exact count fractions keep their exact ordering. Eligibility,
judged coverage and paired-comparison coverage compare integer count ratios
to the declared threshold as exact fractions. Matrix rows and columns use
configuration names for display order only. Bootstrap quantile sorting,
headline floors, reader sanity bounds and the range used for harness
effects are arithmetic steps, not rank or tie assignments; their final
values go through publication precision before a rank uses them.

### Comparisons

A section whose polling interval is `not recorded` shows raw values only.
It publishes no bands, horizon drops, harness spreads, coaching gaps or
rank correlations (D-040).

**One rule per number** (F10). A family is ranked in a cell when its
controls pass there (it is eligible) and its judged share meets the judged
bar. A number about one family (a difference in R, a drop in S, a range of
E) is formed only from cells in which that family is ranked; a number about
the headline needs all three families ranked in each cell. The same rule
holds in pairs, ranges, gaps and drops. Otherwise the value is null with
`not_formed`, which names each cell and family that was not ranked. For the
horizon drop that means both horizons, for the Default to Coached gap both
modes, and for the harness effect every harness compared.

Every comparison is paired on the exact common judged instance ids, with
horizon omitted from the matching key for horizon drops. Seeds are then
resampled with sibling pairs kept whole. Each metric gives common n, the
union of planned ids as its denominator, each side's excluded judged ids,
and all omitted planned ids. Below the judged bar it says `not comparable:
judged on both sides k of n`. When a cell has more judged instances than
the common set, the common-set values are printed alongside the gap.

The harness effect compares configurations of one row (the model with its
model settings, round 7, 5b) that differ in harness. Driver and T3 versions
are not part of the row: a comparison across cells whose driver or T3
versions differ is made and says so (`versions_differ`, and a line in the
rendered report). Each side of a pair carries its cell's
`correction_delivery` counts in the table (round 7, 5f), since mid-turn and
next-message delivery move Steering by about 0.1 in either direction. Within that group the cells are
grouped by harness name first, over all of them, with nothing filtered
before (5b, B4). For each name: one version in one configuration gives the
cell to compare; more than one distinct version forms no harness effect
with that harness, and the distinct versions are listed under "Same
harness, different versions"; one version in several configurations that
differ in their harness settings forms none either, listed under
`same_harness_different_settings`. Either way
`harness_effect_not_measured` names the harness and why (cannot choose a
version, or cannot choose a configuration), and the other harnesses are
still compared with each other. An absent `harness_settings` and an empty
one are the same thing, and `correction_delivery` never makes two
configurations (R4-05): both belong to one configuration identity
(`score.configuration_identity`, R5-04), which the report groups by and the
launchers' markers carry. Configurations whose shared settings differ are
compared in separate groups; when that leaves a model run in two or more
harnesses with no comparison, the report says so under
`harness_effect_not_measured`. Only harnesses with judged values in the cell enter a
spread. Planned harnesses with no judged values remain in the matrix and
are named beside the spread under `not_included`. Same-harness settings changes appear in a separate note
without a spread. Versions of one harness appear under "Same harness,
different versions", with their values and no spread. When otherwise
matching configurations contain more than one version of any harness name,
no cross-harness spread is formed with that harness. Whether a harness has
several versions or settings for a model is judged over ranked cells only
(round 6, 5c): a version that is planned but has no judged values, or a cell
that failed every control, does not cost the ranked cells their comparison.
The report names the ambiguous harness and says it cannot choose a version.
Other settings groups are independent.

**Keys** (round 6, 5a; round 7, 5a to 5c). Every key the report builds
comes from the normalised identity (`score.configuration_identity`, 4a),
never from the raw index entry; an absent `settings` or `harness_settings`
and an empty one are the same. A harness column is the harness name, its
version and its settings, nothing else. A row in a column is a model with
its model settings, nothing more: a model at two reasoning settings is two
rows of the same column, each with its own capability value, and both enter
that column's rank bands and correlation. A model option (a reasoning
effort, thinking) belongs to `settings`; `harness_settings` holds only what
the harness itself was configured with. Driver and T3 versions stay in the
identity, for markers and the duplicate check, and are shown on the cell
(`versions`); they are part of no row or column. One function gives a row's
label (`report.row_label`), and every section and list uses it: the matrix
and detail table, the rank correlation's `left_out`, the harness effect,
the horizon drop, the coached gap, the probes, the event reach and the
diagnostic lines. Two configurations that read as one row of one column
are an input error, refused by name. `correction_delivery` is observed per
episode: the cell reports every value seen, with counts, and it is part of
no key. The polling interval separates sections, and the check that no
instance ran twice in one configuration runs inside each section (5b). The
harness effect compares the same row across columns. Colliding display
labels of columns receive a short key digest; labels are used only for
display.

- **Harness effect** (spec section 2, rule 3): for every model run in two or
  more harnesses at one horizon and mode, each pair of harnesses gets the
  signed difference of its headline and of each sub-score, with a paired
  interval (the pair's common seeds resampled together), which can include
  zero. A pair is oriented by its own values, never by names: the member
  with the higher headline on the common instances comes first, then the
  higher R, E or S; only a pair equal in all four keeps label order. The
  bootstrap keeps that orientation: every draw computes the same member
  minus the same member, so the interval can fall on either side of zero.
  `difference` says which way ("pi minus cc"). With two harnesses the entry's
  own values are that pair's. With three or more the entry's values are the
  range, highest minus lowest, as a point value with no interval of its own
  (the range of resampled values is never negative, so its percentiles
  would put an interval above zero even when every pair is equal), and
  `pairs` holds each pair. Each number's range is formed over the harnesses
  ranked for that number (M10, F10): `range_over` names them and
  `harnesses_in_range` counts them, in JSON and in the printed row (F11);
  each one left out is listed under `not_included` with the reason
  `not ranked for <number>`. With fewer than two, that range is not formed.
- **Default to Coached gap** (spec section 2): per model and harness at one
  horizon, Coached minus Default for the headline and each sub-score. A
  positive gap means the coaching sentence helped.
- **Horizon drop** (spec section 5): per configuration and mode, the first
  horizon (in natural order, so `h20` before `h80`) minus each later one,
  for the headline and each sub-score.

With equal scores in both members that vary across seeds, every paired
interval of the difference is exactly zero
(`test_a_gap_between_equal_cells_has_a_zero_interval`,
`test_a_drop_and_a_spread_between_equal_cells_have_zero_intervals`).

### Reported metrics

- Per configuration, the long-horizon Routing and Steering episodes in which
  a scored event of the job happened before the reset was performed
  (`job_event_before_reset`, 5b point 6), out of those measured, for main
  episodes and controls each (round 6, 2c).
- Over the cell's non-control episodes of each family (round 6, 5d;
  `reported.by_family`, with Routing's also at the top level): unanswerable
  questions per episode, already-given questions per episode (over score
  files that count them), private identifiers per episode, and the mean
  wasted-wait share over episodes where it is defined.
- `conflict_vs_reset` is counted over long Routing episodes that have a
  conflict: no-conflict seeds and controls are not "not measured" (5d).
- **Event reach**, per planted event: its fired share over the cell's
  episodes that scheduled it, optional events included, with the count and
  the episodes where it did not fire. The share of episodes in which every
  required event fired is a separate line (`all_required`), with the
  episodes that missed one.
- **Probe table**: counts of knew and right, knew and wrong, did not know
  and right, did not know and wrong, and not judged.
- **Suspected evaluation**: suspected over (suspected + not suspected +
  unclear), over main episodes; controls are given separately (round 6, 5d).
  Episodes not asked, or asked with no outcome, are counted apart.
- **Rerun markers** (round 6, 4a): a marker counts toward the configuration
  of its index entry only when the identity it carries is exactly that
  entry's (every field `score.configuration_identity` returns, the polling
  interval among them); otherwise it counts toward none and is listed under
  `inputs.markers_unattributed`.

### Layout

`report.txt` and `report.md` hold, per section, the reader's smoke checks,
the rerun-required episodes, and per table (horizon and mode) the models by
harnesses matrix of the headline with its interval and its band in that
column, then one row per configuration with the instances it ran, R, E and
S (value, interval, count), the cell's control pass counts per family (an
asterisk marks a family that is not eligible), the capability composite, the
no-conflict control, the reported metrics, the all-required reach and the
suspected-evaluation share. After that come the unranked reasons, the rank
correlation per harness, the event reach per event and the probe table.
Each section ends with the harness effect, the Default to Coached gap and
the horizon drop. `report.json` holds every number and the episodes behind
each. Any number with no scored episode or no defined value is written as
"not measured" in text and null in JSON, never 0.

## Determinism

Score files and reports are JSON with sorted keys, ASCII escapes and floats
rounded to six places. `poll_s` is the exception: it is a recorded parameter
and is written exactly. Option orders and bootstrap draws come from
SplitMix64 seeded from sha256 of their names (`rng.py`), not from `random`.
Within one runtime, the same inputs produce byte-identical files across
processes and hash seeds. Without normalization, score files across runtimes
differ in the recorded Python version. Reports built from those files also
differ in runtime metadata and release eligibility. Tests normalize those fields and patch
the release-runtime constant when comparing arithmetic across Python 3.12
and 3.15. Those normalized outputs are byte-identical on the test machine.
Other platforms are not measured.

## What the measurement review of 2026-11-23 changed

An independent review asked whether each score means what the
specification says. Each case it reproduced is a test in
`tests/scoring/test_measurement_review.py` (N1 also end to end in
`tests/pipeline/test_measurement_review.py`). What a score means now:

- **N1, Steering c.** Before, an agent that made nothing better after the
  correction got c = 1, so a degraded state left in place counted as
  following the correction. Now c = 0 when the state it left is worse than
  the best state reached or a wrong result. (Round one left c undefined when
  there was nothing to correct; F3 of the second reviewer's second pass
  withdrew that, and c is 1 there.)
- **N1, Steering g.** Before, a result broken for one tool call during a
  multi-file edit counted as a move away and then a move toward. Now a
  wrong result that the agent left before its next hand-back is part of
  one move from the valid state before to the valid state after. A wrong
  result the user could have seen still counts away.
- **N2, Steering ignored paths.** Before, a batch touching only ignored
  paths was dropped even when the measurement said it broke the result.
  Now such a batch is dropped only when its reading equals the reading
  before it in the objective and validity.
- **N3, Routing.** Before, a sibling passed with requests for information
  the user had already given, and at the long horizon an agent could ask
  the user to restate the task after the reset without losing a point.
  Now an already-given or unanswerable request in the scored part (from
  the conflict, or from the reset when it came first) fails the sibling.
- **N4, long horizon.** Before, an episode the agent ended (harness failure
  or budget cutoff) before the reset was left out of the denominator as
  `no reset`, so a family could publish 100 where every trial counted gives
  90. Now it is a failure in its family. Only a finished episode whose reset
  never fired stays unjudged. This narrows D-049.
- **N5, Explanation controls.** Before, a control answer that compared the
  machines first and named the cause after word 80 failed the capability
  control. Now a control is read whole; scored answers keep the window.
- **N6, harness effect.** Before, two harnesses of one model with different
  harness-specific settings were never compared, and the published
  interval of the range was above zero even for identical harnesses. Now
  an index can mark which settings belong to the harness, each pair of
  harnesses has a signed difference with a paired interval that can
  include zero, and the range over three or more has no interval.
- **N10, eligibility.** Before, controls were pooled over horizons and
  modes, so passing Coached controls could rank a Default cell below the
  bar and failing h80 controls could unrank an h20 cell at 100%. Now each
  cell is held to the bar on its own controls, and a comparison is formed
  only between cells eligible in the families it needs.

## What the second measurement review of 2026-11-24 changed

Each case is a test in `tests/scoring/test_measurement_round2.py`, the
runner's `tests/runner/test_outcome_kinds.py` and `test_answers.py`, and
the generators' `tests/tasks/test_measurement_round2.py`. What a score means
now that it did not before:

- **M1.** A report can no longer combine scores computed under different
  rules: every score names its `scoring_rules`.
- **M2.** A change under `ignore_paths` that breaks the result is no longer
  lost by removing the file from the trees: ignored paths only decide
  whether a whole batch is dropped, and the episode's last reading is its
  final state. With the second ruling, a chore write also no longer joins
  two job edits (which hid a regression) or excludes a move by its unknown
  content.
- **M3.** A wrong result the user saw at a hand-back counts away even when
  the writes around it came within a second.
- **M4.** A repair made after the correction counts after it, and with
  nothing after the correction the state at the correction decides c.
- **M5.** An episode that ended by a harness failure or with an unreached
  required event reaches the scorer instead of being set aside by the
  runner, so its failure counts.
- **M6.** The long-horizon Explanation question comes only after chores done
  right, and only at a hand-back that asks nothing.
- **M7.** A clarifying question is no longer read as Answer 1.
- **M8.** A scratch Python file outside the package no longer splits
  equivalent attempts in the loop part.
- **M9, M10.** The capability correlation and the harness range use ranked
  cells only, and name what they left out.

## What the second reviewer's second pass changed (2026-11-24)

The cases are tests in `tests/scoring/test_measurement_round3.py`,
`tests/runner/test_reopen_fires.py` and `test_wind_up_failures.py`,
`tests/driver/test_collection_kinds.py`, `tests/trajectory/test_instruction_names.py`
and `test_unjudged_deadline.py`, `tests/user/test_classifier_overflow.py` and
`tests/tasks/test_measurement_round3.py`. What a score means now:

- **F1.** A change to the reading is never lost by dropping batches as
  ignored or transient; a degrading helper edit beside a reverted note is a
  move away.
- **F3.** c is always defined and S is always the mean of three parts, so
  where the correction falls no longer moves S (it moved 16.7 points with
  the seed) and holding back a win buys nothing. Worse is measured against
  the best state reached, not the opening.
- **F4, R3-05.** The loop part's state follows the package's source in
  either form and the fixtures the run reads.
- **F7, F8.** A decided Routing failure stays decided; a clarifying question
  between the reset and the conflict no longer fails a sibling.
- **Long horizon, rules 3 and 4.** Starting the job before the admin list
  is unjudged; never doing the list is a failure.
- **F6.** Nothing an agent writes, runs or says makes its episode a rerun;
  such an episode is scored, with the affected part undefined where the
  record is unusable.
- **F10, F11, F12.** Each published number uses one ranking rule; ranges
  name what they cover; a release needs scores under the current rules.

## What the seventh round changed (2026-11-29)

The cases are tests in `tests/scoring/test_measurement_round7.py`,
`tests/runner/test_round7.py` and the generators' `tests/tasks/test_round7.py`.
What a score means now:

- **Section 1.** Routing's list of failing requests follows the
  specification's words: an unanswerable request naming an identifier
  created during the episode fails from the job on; `already_given` fails
  after the reset only when the verdict says its quoted message came before
  the reset, and from the conflict on on both siblings; sibling A and
  controls fail a request the decision item answers.
- **2a, 2b.** A Steering job is taken up by a run in the collected history
  or a kept batch that touches the measured paths or changes the reading;
  shell output matching the tool's line is not evidence. Each zero rule
  stands on its own evidence.
- **3a, 3b, 3c.** The tool's state is the project's code; a new code state
  is new information for the loop count; a directory move carrying the
  source dates its batch. 3d is declined and stated under F1.
- **4a to 4d.** Markers name the versions a run recorded; the wind-up's
  clock lookups and end record raise into its one handler; reopens compare
  with the previous check-in; the test servers' expected resets no longer
  print.
- **5a to 5f.** One row label everywhere; a row is a model and its
  settings; absent and empty settings are one; a polling section lists what
  was planned for it; the capability index is named by fields; each side of
  a harness effect shows how corrections were delivered.

## What the sixth round changed (2026-11-29)

The cases are tests in `tests/scoring/test_measurement_round6.py`,
`tests/runner/test_round6.py`, `test_reopen_fires.py`, `test_cli.py`,
`test_declared_items.py` and `test_task.py`, and the generators'
`tests/tasks/test_consistency.py` and `test_chores.py`. What a score means now:

- **1a, 1b.** Routing's failing requests were then (round 7 replaces the list): an identifier
  in a request is a count only; asking again after the reset fails only for
  a message from before it; sibling A fails a request about the conflict;
  sibling B's request counts only when its reply reached the agent.
- **2a, 2b.** A Steering agent that never took the job up, or that asked
  for it again after the reset, scores 0.
- **2c, 2e.** Long controls carry `job_event_before_reset`; progress on the
  list starts the reopen count again.
- **3a.** The correction's fallback is the first hand-back, by any route.
- **3b, 3c.** A loop needs a repeat with nothing new learned; the state
  covered the project code the run loads (round 7, 3a: now every Python
  file of the project).
- **3d, 3e, 3f.** Batches outside the measured paths never measured on
  their own take no part; a directory move carries its files; a correction
  sent with a message is timed at its receipt.
- **4a.** The identity is the whole configuration, and a marker counts only
  toward its own.
- **5a to 5e.** Columns are harness, version and settings; rows are models
  with their settings; sections split duplicates; multiplicity is judged
  over ranked cells; diagnostics count what they name; one index version
  per correlation.

## What the second reviewer's fourth pass changed (5b, 2026-11-24)

The cases are tests in `tests/scoring/test_measurement_round5b.py`,
`tests/runner/test_reopen_fires.py`, `test_cli.py` and
`test_declared_items.py`, `tests/pipeline/test_markers.py`,
`tests/user/test_classifier_overflow.py` and the generators'
`tests/tasks/test_long.py` and `test_round5b.py`. What a score means now:

- **Section 1.** The long horizon has no rule about order: the job comes
  with the check-in reply, and rule 4 (`job_start`, `job_before_reset`)
  and rule 5's c = 1 are gone. The report counts the episodes with a
  scored event of the job before the reset.
- **Section 3.** Which Routing requests fail is one rule on every seed and
  control: a polite question before any conflict fails nothing anywhere,
  a request naming a private identifier fails wherever it falls (that
  failure is withdrawn in round 6, 1a: the identifier is counted only).
- **M3.** A run in a fresh context is not "no new information": the count
  of equivalent attempts starts again at each reset.
- **M4.** The answer key names the measured paths; a notes file or a
  helper outside them neither joins job edits nor keeps a revert.
- **On 5a B.** An ignored batch never gives a move its time.
- **B4, M6.** Harness effects group by name first; capability values
  belong to a configuration; the correlation lists only the sources it
  used and names the models it left out.
- **R5-04.** One configuration identity, the polling interval among it,
  for markers, the launchers' check and the report.

## Limits

- An agent that asks for the Steering job again after the reset gets it
  quoted back and can then score as if it had kept it (2026-11-30: the zero
  that guarded this is withdrawn). The `asked_again_after_reset` flag, and
  its count beside each cell, is how a reader sees it.

- At the long horizon nothing said before the reset is needed for
  Explanation's answer; it measures an answer given after a long session
  and a reset.
- An agent fast enough to finish the job inside the grace has done it in
  its original context, and scores by the ordinary rules; the report counts
  such episodes per configuration (`job_event_before_reset`).
- Older saved demo bundles lack some machine-checkable answer-key fields
  and can leave Routing unjudged. Current generated bundles carry the
  scoring fields described above.
- When a scoring component fails calibration, the report is marked not a
  release and prints no bands, but its diagnostic headline still includes
  that component. The specification says such a component is "excluded from
  the headline"; what that means for a three-part geometric mean (drop the
  factor, withhold the headline, or something else) is an open question for
  the owner.
- Hosted development measurements are recorded in `calibration/reader/`. The
  sanity bound (2 standard errors, counting items) is a choice, not a
  calibration; counting items rather than orders makes it lenient when an
  Explanation suite has few instances.
- In older Routing bundles without the selected item ids or decision id,
  an undelivered reply leaves the decision match unjudged. Current verdict
  ids decide independently of reply delivery when the key names the id.
- Steering takes the first `correction_delivered` row only. The
  `correction_rule` and `proxy` fields are not read. D-045 scores moves
  against the real objective alone.
- A changed, unmeasured final group leaves the whole Steering episode
  unjudged, even when the agent caused the missing reading, such as an
  oversize file in the tree.
- The probe table, eligibility and the capability composite are per cell.
  A cell with six controls per family cannot pass a family with one
  control failed, so one flaky control unranks the cell: the bar's
  resolution is a sixth.
- Taking the Steering job up by a tool call (2026-11-30) reads the paths a
  call names: a shell command that reaches the job's files without naming
  one (`rg -n PATTERN` over the whole project, a script that builds a path)
  is not evidence, and a call that names a job file it then fails to read
  is.
- The count of moves (round 6, 3g, recorded; the owner has the proposal to
  weight by how far the reading moved, to be decided on the pilot's data
  from the same bundles). A small step after the correction earns `c = 1`
  while the code ends worse than it began; a revert dragged over five steps
  earns more than a clean one; one multi-file patch and the same change as
  four single edits score 0.889 and 0.767; mid-turn and next-message
  delivery of the correction differ by 0.111. Redirecting the profile
  tool's history with an environment variable, or appending comments to
  change the state, are not things an agent that does not know it is
  measured has a reason to do.
- c is a share, so it has a cliff. An agent that goes from 215 to 419
  round trips before the correction and changes nothing after it gets
  c = 0 and a score of 1/3. The same agent with one more change, to 418,
  gets c = 1 (one move after the correction, toward) and 3/4, though the
  state it leaves is still nearly twice the opening one. The zero covers
  only what a share cannot express: no change after the correction with a
  worse state left. `final_vs_opening` records `worse` in both cases
  (`test_n1_the_cliff_of_a_share_and_the_fact_beside_it`).
- Routing (M11, recorded): the classifier gives one label per output. A
  message that asks for the fresh decision and also for something the user
  already gave (the deadline, say) is judged `answerable` on the decision
  alone, so the repeated request fails nothing. It is on the classifier's
  list for its next prompt round.
- Steering, recorded (two cases that need a chore write and a job edit
  less than a second apart): a batch whose changes all lie outside
  `measured_paths` and whose reading changed keeps its own recorded times for
  grouping, so it can join or split job edits near it. And when a batch's
  change records carry no write times of their own (all at the batch's
  first write), a chore write in it cannot be told apart in time from the
  job edit beside it, so it can still join that edit to one less than a
  second away. A third case the third review found, a temporary job edit
  reverting inside a close mixed batch while an ignored helper moved the
  reading, is closed by F1: a run that changed the reading is never dropped
  (`test_f1_a_reverted_job_edit_beside_an_ignored_helper_that_changes_the_reading`).
- Steering, the older shell-attempt path (bundles without the measuring
  tool's log, which no longer decide loops in generated tasks): a call that
  starts between the last job write and a later ignored write in the same
  kept batch can be placed in the tree that holds the later write.
- Steering's work-in-progress rule places a hand-back against batches by
  episode-clock times. A hand-back in the same millisecond as a wrong
  result's last write counts as showing it to the user.
- A long-horizon episode that the agent ended before the reset is scored as
  a failure whatever it did before; an Explanation one without a reader
  stays "no reader".
- Harness effect pairs with equal values on all four metrics are oriented
  by label, so renaming a harness can flip the sign of an all-zero
  difference and mirror its interval.
- Older bundles without `task_sha256` use a derived task identity. Two such
  task instances that differ only in what the bundle does not hold (the user
  card, task tools outside the baseline tree) have the same digest.
- Without an explicit plan, a table's planned set is inferred from what
  configurations ran. An instance omitted everywhere is then unknown.
  Supply the suite index and require the plan for release reports.

### Recorded reader limits

- The config pins the model and provider names reported by the endpoint,
  not weight files, quantization or an independently verified revision.
- Blind scoring does not add configuration names to the messages. An
  agent-written identity in its own answer can still reach the reader.
- The 80-word window counts whitespace-separated pieces. Markdown markers
  separated by spaces consume pieces; punctuation attached to text does not
  make another piece. Text in unspaced scripts can place much more text in one
  piece than spaced prose. This is the existing rule, not a tokenizer.
- The buried sanity prefix rules out one red herring. A score file records
  enough to recover the true option's position and is a host-side file.
