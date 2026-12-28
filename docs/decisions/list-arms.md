# List arms

## Question

A C2 or C4 prompt lists the 16 catalog fields the retriever ranks first for
the request and says "use only those field names". In the hosted passes of
2026-09-26 that list gave no more correct answers. A later reading of the
same passes found one reason: when the list lacks a field name the reference
answer needs, the models use that name less often than with no list at all.

The passes cannot say what does this, the sentence about the list or the list
itself, nor whether a list with every needed name would help. Two new prompt
arms ask that. `open` swaps the sentence for one that calls the list
incomplete, and changes nothing else; `full` keeps the sentence and puts the
missing names into the list.

This note is part of the protocol. It holds the arms, the runs, the readings
and what each outcome would mean, and was written on 2026-12-28, before any
request it governs.

## What was known

`scripts/list_reading.py` reads the counted hosted test passes and the ten
hosted dev passes of 2026-09-26 into
[`post-hoc.json`](../results/list-arms/post-hoc.json), over ready requests
only and as defined under Readings. The date is the one in the run ids, when
the prompts were frozen; the test passes were sent on 2026-10-01. The list
minus no list:

| Over the pairs of answers | Test: 4 models, 40 cases | Dev: 10 models, 12 cases |
| --- | --- | --- |
| Needed names the list lacks, used | 392 to 269 of 494, -0.249 [-0.325, -0.164] | 224 to 135 of 306, -0.291 [-0.391, -0.196] |
| Needed names the list holds, used | 456 to 499 of 563, +0.076 [0.014, 0.142] | 352 to 404 of 457, +0.114 [0.024, 0.171] |
| Strong exact | 406 to 381 of 617, -0.041 [-0.105, 0.023] | 250 to 241 of 459, -0.020 [-0.171, 0.108] |
| Silent-wrong | 58 to 102, +0.071 [0.023, 0.122] | 52 to 94, +0.092 [0.013, 0.171] |
| Invalid | 102 to 56, -0.075 [-0.126, -0.026] | 111 to 66, -0.098 [-0.197, 0.028] |
| Abstained | 28 to 57, +0.047 [0.014, 0.081] | 26 to 46, +0.044 [-0.013, 0.094] |

On the names the list lacks, 2 test cases went up and 23 down, and 0 dev
cases up and 8 down; the dev count is too small for a reading by the
project's rule. The list helps where it holds a needed name and hurts where
it lacks one.

Three test cases weigh much here. They need `tcp.flags.reset`, which none of
their lists holds. Without them the list minus no list reads -0.210 [-0.281,
-0.133] on the names it lacks and -0.014 [-0.077, 0.045] on strong exact.

Silent errors rose most where the reference answer tests a flag, that is,
compares a field with true or false: on test, both answer forms together,
from 30 to 66 of 248 pairs, against 28 to 36 of 369 elsewhere. On the 28
requests whose list held every name of the reference answer they rose only
there, from 15 to 33 of 100 pairs, against 9 to 7 of 117. These are 9 cases
each, too few for a reading by the project's rule. Four of the 28 lists lack
`tcp.srcport`, which their requests need and the reference answers do not
test (Limits).

This reading is post hoc: it was made after every score above was public,
and the test passes themselves suggested it. The arms are therefore a
registered follow-up on a split that has been read before, not a fresh
confirmation. None of their numbers replaces one of the
[locked test result](../results/locked-test-v1.md).

## Arms

Every arm is asked in both answer forms, display filter and typed IR.

| Arm | Conditions | Sentence about the list | List |
| --- | --- | --- | --- |
| `none` | C1, C3 | none, as frozen | none |
| `closed` | C2, C4 | closed, as frozen | the ranker's 16 fields |
| `open` | C2, C4 | open | the ranker's 16 fields |
| `full` | C2, C4 | closed, as frozen | 16 fields, every needed name among them |

The closed sentence stays as it is:

> INPUT_JSON.retrieved_fields lists ranked catalog fields for this request;
> use only those field names. When that list is empty, no catalog field
> matched; use standard Wireshark field names.

The open sentence is added beside it in `src/dfilterforge/generation.py`:

> INPUT_JSON.retrieved_fields lists ranked catalog fields for this request.
> The list may be incomplete: when it lacks a field you need, use the
> standard Wireshark field name.

It also drops the sentence on an empty list, which no dev or test prompt
needs, since every list there holds 16 fields. Its wording was fixed before
any request, and no answer on dev changes it.

`none` and `closed` are the frozen C1 to C4 prompts byte for byte. They are
sent again so that all four arms meet the same endpoints in one session; the
new answers are never mixed with those of the 2026-09-26 passes.

### The full lists

`full` is an oracle. Its prompts hold names from the reference answers on
purpose, so it is no candidate system, and none of its scores may stand
beside one. It shows roughly what a perfect retriever could gain under the
closed sentence.

The gold-side script `scripts/full_list_data.py` writes the entries to
`data/field-lists/full.json`, and the prepare reads that file, so the prompt
side still imports no gold. For each ready request it takes the field and
protocol names the reference answer tests and the ranker's list lacks. In
alphabetical order they take the places of the lowest-ranked entries the
reference answer does not use, each shown as the ranker shows that field.
So a list keeps its length and loses no needed name. Of the 80 ready test
requests 52 get another list, by 68 entries in all; of the 24 on dev 13 do,
by 16. On every other request, those without a reference answer included,
`full` repeats the `closed` prompt byte for byte.

## Runs

Three of the four models of the counted test passes answer the arms, each
with its registered config, slug and call options
([test runs](test-runs.md), runs 1, 3 and 5). `qwen3.5-122b-a10b` is left
out: on 2026-12-27 OpenRouter listed neither its Novita endpoint nor its
registered fallback, only one endpoint of unknown quantization. The other
three were listed at the bake-off's quantizations and prices.

One prompt set serves every model of its split. The first two test sets take
the last two of the freeze record's 32 admissions; the `full` test set needs
a 33rd. For it the limit in `src/dfilterforge/held_out.py` goes from 32 to
33, in a commit of its own. The limit only says how many test prompt sets
are expected: each still needs its own digest in the record, and no earlier
admission changes.

| Prompt set | Conditions | Prompts |
| --- | --- | ---: |
| `dev-qwen3-32b-open-2026-12-28` | C2, C4, `open` | 80 |
| `dev-qwen3-32b-full-2026-12-28` | C2, C4, `full` | 80 |
| `test-qwen3-32b-frozen-2026-12-28` | C1 to C4, `none` and `closed` | 448 |
| `test-qwen3-32b-open-2026-12-28` | C2, C4, `open` | 224 |
| `test-qwen3-32b-full-2026-12-28` | C2, C4, `full` | 224 |

A run id is its prompt set's, with the model's own name in place of
`qwen3-32b`. The configs are
`docs/decisions/evidence/bakeoff/configs/<model>_deepinfra_enabled-false.json`.

| Model | Dev caps, USD: `open` / `full` | Test caps, USD: `frozen` / `open` / `full` |
| --- | --- | --- |
| `qwen3-32b` | 0.015 / 0.015 | 0.06 / 0.04 / 0.04 |
| `qwen3.5-9b` | 0.02 / 0.02 | 0.065 / 0.045 / 0.045 |
| `deepseek-v4-pro-0813` | 0.16 / not sent | 0.60 / 0.43 / 0.43 |

The caps hold 1.985 USD against 1.73 USD expected from the 2026-09-26
passes' charges. To stay under 2 USD, deepseek-v4-pro-0813 answers only
`open` on dev.

Rules, which for these runs take the place of those in
[test runs](test-runs.md): an outage is defined more widely, and a raised cap
is not committed first but stands in its run's manifest.

1. Dev goes first and checks the pipeline alone; no dev score is read as an
   effect. A model answers the test sets only if each of its dev runs is
   complete, at least half of its 80 answers arrived, none of them reasoned,
   all came from the provider that the config pins, at most 12 are malformed as
   scoring counts it, and all were charged as the last paragraph of this
   section expects. If only a charge is off, the model waits until the owner has
   found the cause.
2. On test a model answers `frozen`, `open` and `full`, one after another.
   Models may run side by side.
3. A call sends the settings of its model's 2026-09-26 pass with
   `--gate-first --max-attempts 3 --min-interval-seconds 1.0`. Items left
   pending by a rate limit or another transient failure are sent again with
   `--resume`, after a pause. A call ends at its first timeout, lost connection
   or HTTP 5xx, unlike in the 2026-09-26 passes; the run is then resumed.
4. A run ends when no prompt is pending, after 30 calls, or when its cap is
   spent without one answer. If fewer than half of its prompts are answered
   then, it is an outage, unless the reasoning gate stopped it (rule 6). An
   outage is sent once more from scratch, its id with `-r2` before the date,
   and only this second try counts. The reading states how many answers the
   first one had and what it was charged at most, from its `run_manifest.json`,
   published as `docs/results/list-arms/first-try-<run id>.json`.
5. HTTP 401, 402 or 403 stops the model that meets it until the account is
   fixed. A budget stop after an answer pauses its run, whose cap may be raised
   while the charges so far and the caps of the runs still to come stay within
   2.00 USD. No re-run starts beyond that either.
6. A test run that stays incomplete and is no outage, that is an outage again
   as `-r2` or cannot be sent again under rule 5, that the reasoning gate
   stops, or that is not sent is not run.
   `docs/results/list-arms/not-run.json` gives the reason under the run's
   registered id, without `-r2`, and its model leaves the contrasts that
   need it.
7. No wording, list, prompt or rule changes after the first request. A null
   result is published as measured.

The slug `deepinfra` now also matches a cheaper and a dearer service tier of
each endpoint; the [bake-off note](model-bakeoff.md)'s sentence that a base
slug matches no service tier described September. Before the session the
account's default service tier is set to the standard one, the only tier these
endpoints were listed with in September. The client records no tier, but a
charge hints at it. In the 2026-09-26 passes both Qwen models' answers and the
display filters of `deepseek-v4-pro-0813` were all charged the listed price,
and the same is expected here. That model's typed IR answers were charged less
in 296 of 303 cases and never more, as fits prompts served from its provider's
cache. The reading counts every run's answers charged below, at and above the
listed price, for each condition.

## Readings

`scripts/list_reading.py` computes every number, from the scored test runs
and over the 80 ready requests.

- A needed name is a field name with a dot in the reference answer's
  canonical IR, counted once per request. Protocol names, such as `tcp`, are
  not counted. The ranker's own list for the request holds it or lacks it, in
  every arm.
- An answer uses a name if its display filter mentions it as a whole name
  outside quoted text, or a `field` of its typed IR is that name. An answer
  that parses as JSON is read even if scoring calls it malformed; any other
  answer uses none.
- A pair is one model, request and answer form answered in both arms. Every run
  turns reasoning off, and a pair is left out if either answer reasoned or is a
  provider failure. An answer reasoned if the provider reports reasoning tokens
  for it or returns reasoning text. The reasoning gate looks at the first
  answer of each call alone, so the document counts the answers that reasoned.
- A reading is the first arm's share minus the second's, of needed names
  used or of pairs with one outcome. Counts are summed inside a case, and
  the 40 cases are resampled with the project's bootstrap: sorted case ids,
  1,000 resamples, seed 17, percentile interval. Every reading resamples all
  40, also one that leaves requests out; a case with nothing to count then
  adds nothing.
- It is above or below zero only if its interval excludes 0 and at least 10
  cases have unequal sums in the two arms; otherwise it is inconclusive. An
  interval that ends at 0 does not exclude it. Where nothing was counted it
  is not read.

Primary: of the needed names the ranker's list lacks, the share used, `open`
minus `closed`, pooled over the models and both forms. Expected above zero.
On these three models' 2026-09-26 passes `closed` minus `none` was 293 to
201 of 366, -0.251 [-0.325, -0.170]; `open` would have to give all of it
back to reach about +0.25.

Secondary, pooled and for each model:

- strong exact, silent-wrong, invalid and abstained, for `open` minus
  `closed`, `closed` minus `none` and `open` minus `none`;
- the needed names the list lacks, `closed` minus `none` and `open` minus
  `none`, and those it holds, `open` minus `closed`;
- `full` minus `closed` on the needed names the ranker's list lacks,
  expected above zero, and `full` minus `closed` and `full` minus `none` on
  strong exact and silent-wrong. The outcomes are also given apart for the 52
  requests whose list changed and the 28 whose list did not;
- silent-wrong by answer form and by whether the reference answer tests a
  flag, pooled, for every contrast, over all requests and apart for the 52
  and the 28. The same earlier passes suggested this one (What was known).
  The 28 hold 9 cases with a flag and 9 without, so their cells only describe.

Sensitivity: every contrast is also read without the three cases that need
`tcp.flags.reset`, and without the three whose requests leave out packets
from port 443 (Limits). Where a reading above or below zero turns
inconclusive without one of these groups, the results say so, give the
difference and interval without it, and say whether the interval or the
number of unequal cases turned it.

The secondary readings carry no correction for their number, so one of them
alone is weak evidence. The document holds every measure of every contrast;
the others only describe. On strong exact the three models' interval was 0.13
wide on 2026-09-26, so a difference below about 0.07 will most likely read
inconclusive.

## What each outcome would mean

On the needed names the ranker's list lacks:

- `closed` minus `none` says whether the loss came back. Below zero: it did.
  Not below zero: it is not shown again, and these runs cannot say what
  caused the earlier one.
- `open` minus `closed`. Above zero: the models use more of these names with
  the open sentence than with the closed one. If the loss came back, changing
  that one sentence undoes at least part of it, by dropping the order or by
  its hint; these runs cannot tell which (Limits). Inconclusive: no evidence
  that the sentence matters, and the interval says how much it could still
  matter. Below zero: the open sentence costs names, set against the closed
  one.
- `open` minus `none`. Below zero: the list costs names under the open
  sentence too. Inconclusive: no such loss is shown, and the interval says
  how large one could still be. Above zero: the open list even brings in
  names that it lacks.
- `full` minus `closed`. Above zero: the models use names that they are
  given, and the readings of `full` below show what a complete list is
  worth. Not above zero: no evidence that they do, and `full` then says
  little about that.

On strong exact:

- `open` minus `none` above zero: an open list gives these models more right
  answers than no list. If silent-wrong is above zero too, pooled or in a
  cell by form and flag, it also gives more silent errors, and neither alone
  decides; if it is inconclusive, the results name the upper end of its
  interval beside the gain. Below zero: even an open list costs right
  answers.
- `full` minus `none` above zero: a complete list gives more right answers
  than none, with the same words on silent-wrong. Better retrieval is worth
  the effort only if `full` minus `closed` is above zero too. Below zero:
  even this complete list costs right answers under the closed sentence, so
  finding the missing names is not enough; a ranker that puts them higher is
  not tested (Limits).
- Either of them inconclusive: no gain is shown, and the upper end of the
  interval is the largest gain that these runs leave open. The smaller that
  end is, the less such a list can be worth to these models. For `full` it
  also bounds what a better ranker could bring over no list under the closed
  sentence, if the rank of a name does not matter (Limits). What such a ranker
  could bring over the present one is read from `full` minus `closed`.

`open` minus `closed` on the outcomes says what the change of that sentence
does to the answers. Above zero on strong exact or below zero on
silent-wrong, it helps on that measure; the other way round it hurts;
inconclusive, no difference is shown and the interval bounds it. Below zero
on the names the list holds: it also costs names that are listed.

On silent-wrong by form and flag: against `none`, above zero says that a list
adds silent errors on such requests, not why, and below zero that it removes
some; between two lists the same words compare the lists. Inconclusive: no
rise is shown, and the interval says how large one could still be. If `full`
minus `none` is above zero in an answer form where the reference answer tests
a flag, and its interval excludes 0 also without the port 443 cases, missing
names do not explain that rise.

## Limits

- The split was read before and suggested the question (What was known).
- Three models on one provider, one pass each at temperature 0, 40 ready
  cases.
- The open sentence drops the order to use only the listed names and also
  hints that the list may lack one, and the arm cannot tell the two apart.
- A model's arms are sent one after another, not interleaved, and the
  document gives each run's times. A change at the endpoint between two arms
  would look like an effect. On the 28 requests with an unchanged list,
  `full` minus `closed` compares equal prompts and shows how large such
  noise is on outcomes and on names the list holds. Those lists lack no
  needed name, so the primary measure has no such check.
- The added entries sit at ranks 14 to 16, where a retriever that found them
  would often rank them higher. If models heed the rank, `full` understates
  a perfect retriever.
- `full` is complete only as far as the reference answers are. The requests
  of `https-without-syn`, `https-syn-no-ack` and `https-syn-or-reset`
  (`mei-1025` to `mei-1030`) also leave out packets that come from port 443.
  Their reference answers do not test that, so no list holds `tcp.srcport`
  for them, `full` included. In the 2026-09-26 passes five `closed` answers
  of `qwen3-32b` left out `tcp.port` 443 instead and were silent-wrong.
- A used name is not a right filter: operator and value can still be wrong.
  Nor does a right filter need every name: in the 2026-09-26 passes 21 of
  these models' 165 right `closed` answers to a request with a lacked name
  left out such a name.
- An answer that abstains uses no name, so a drop in names is partly a rise
  in abstentions: in the 2026-09-26 passes these models used 101 lacked names
  without the list and not with it, 31 of them where the `closed` answer
  abstained.
- The answers to the 32 requests without a ready reference answer are scored
  and published with each run and not read here.

## Records and checks

- `scripts/full_list_data.py --check` rebuilds `data/field-lists/full.json`
  from the gold and the frozen catalog, and the suite runs it. Each prepare
  of an arm records it as `list_arm`, `full` with the file's digest; scoring
  refuses a run whose prompts carry another sentence than its arm's, its
  summary names the arm, and a test compares every committed `open` and
  `full` prompt with the frozen one.
- `scripts/list_reading.py` was committed before the first request, with
  tests on hand-built runs. It refuses a run that is incomplete, that was an
  outage or that the reasoning gate stopped, a re-run whose first try was no
  outage, and a run that did not send its model's settings, prices, host,
  attempts and pacing and its arm's committed prompt set. No manifest records
  `--gate-first`, so that option cannot be checked. CI rebuilds its documents
  with `--check`.
- The script does not check rules 1, 2 and 5; they are applied while the runs
  are sent. The dev runs are published and scored beside the test runs, and
  each run's manifest gives its times, caps and charges.
