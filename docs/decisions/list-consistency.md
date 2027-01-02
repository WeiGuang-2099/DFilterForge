# List consistency

## Question

A C4 prompt lists 16 catalog fields and says to use only those. In 540 of the
1,088 ready rows the SFT adapters were trained on, the target uses a field its
own list lacks (`ready_with_unretrieved_field` in
`data/train/v1/sft-manifest.json`). About half of those rows therefore teach
an answer that breaks the rule in their own prompt. On the field set
`newfield`, whose needed fields no training answer uses, the adapters often
write a name the frozen catalog lacks while the right one stands in the list.
Do the incomplete training lists teach that?

Three parts ask it:

- **Consistent lists.** The same training set, with every row's list
  completed, trains three new adapters. They answer the dev, test and
  field-set prompts as those stand.
- **Flipped lists.** Every field-set request is asked once more with the
  membership of its needed fields turned over: the listed ones leave the
  list, the missing ones enter it. The base model and both sets of adapters
  answer, which shows how far a model's use of a name follows the list.
- **Name snap.** In answers already committed, a name the catalog lacks is
  replaced by the nearest name in the list, and the scorer reads the result.
  It needs no model, so it is the cheap repair the new adapters have to beat.

This note is part of the protocol (List consistency). It was written on
2026-12-31, before any training run or request it governs and before any
snapped answer was scored.
(Run on 2027-01-01; what came out is under [Result](#result-2027-01-02).)

## What was known

Every self-served row in the repository had been scored when this was
written, and the question comes from those scores, above all from the
[field-generalization note](field-generalization.md). The counts on C4, by
the definitions under Readings:

| | Base | SFT 17 | SFT 42 | SFT 2026 |
| --- | --- | --- | --- | --- |
| `newfield`, answers with an unknown field name, of 256 | 16 | 116 | 158 | 152 |
| those among the 145 covered requests | 6 | 61 | 85 | 91 |
| `newfield`, covered requests, strong exact | 0.069 | 0.214 | 0.159 | 0.172 |
| `newfield`, needed fields used when listed, of 517 | 327 | 328 | 223 | 211 |
| when not listed, of 123 | 0 | 26 | 26 | 8 |
| `seenfield`, needed fields used when listed, of 459 | 332 | 459 | 458 | 459 |
| when not listed, of 181 | 1 | 181 | 179 | 180 |

The answers of the hosted models to the [list arms](list-arms.md), registered
three days earlier, had been read as well. No rule here comes from them.

So all three parts are post hoc as designs. They follow up descriptive counts,
and the protocol's rule of 2026-10-18 (Training rules) says that no training
data, prompt or later design choice changes because of such counts. All three
break that rule as later design choices, and the new adapters as training data
too: knowingly, and for these parts alone. That is why each is labelled post
hoc wherever it is shown, and why none changes a registered row, headline, set
or training choice. The new adapters test an explanation; they are no
candidate to replace the SFT rows. The readings below were fixed before the
new answers existed. The snap works on answers that were public, and only its
results were unknown.

## The consistent lists

`data/train/lcs-v1/` holds the 1,299 rows of `data/train/v1/sft.jsonl.gz` in
the same order, with the same ids, requests, targets, system prompt and
assumptions. `scripts/sft_dataset.py` writes both. Only lists differ, by this
rule:

- Every field the row's own filter tests (`ir` in `train.jsonl`) and its list
  lacks is put in, as the ranker shows that field. As many entries leave: the
  lowest-ranked ones the filter does not test. The list keeps 16 entries.
- A field put in stands at a rank drawn from the ranks at which all 1,299
  rows' own lists hold a field of their filter, each occurrence counted, and
  drawn again if it is taken. A row draws with
  `random.Random("17/<row id>")`, its missing fields in alphabetical order.
  The other entries keep their order, and ranks are counted anew. Had the new
  fields taken the places of the entries that leave, near the end, an adapter
  could learn to look there and not at the list.

These lists are built from the training rows' own answers. The rule that a
list is never built from evaluator gold (protocol, Conditions) is about the
lists a scored answer sees, and no dev, test or field-set gold enters these.

The rule changes 681 lists and puts 842 names in: 540 ready rows, and 141 of
the 211 rows whose answer asks for clarification. Those answers use no field,
and their lists are completed all the same. If only the ready rows' lists
were, every list still lacking a field would belong to a row that asks, and an
adapter could learn to ask whenever a field is missing.

The three new adapters are called list-consistent, `lcs` in names.
`training/train_sft.py` trains them on that directory with the SFT recipe, the
seeds 17, 42 and 2026, the same GPU type and the library versions the SFT runs
recorded, and the adapter after the final epoch is the one used (Training
rules, amended 2026-10-06). A seed's two adapters therefore differ in the
lists they saw and in what a GPU does not repeat. Each run's manifest and log
are published in `docs/results/lcs-v1/lcs-v1-s<seed>/`. The reading script
refuses an adapter whose manifest names another base model, seed, recipe,
number of steps, GPU type or library version than its seed's SFT run, or
another training set than the committed one.

The targets still use the same 22 fields, so an adapter can answer every row
from memory in this set as in the first: the set removes the contradiction,
and it does not force reading. It also adds names. The first set's lists held
2,033 of the 2,689 fields the ready targets test, row by row, and these hold
all. A difference can come from the contradiction gone or from the names
added, and these runs cannot tell which.

## The flipped lists

The needed fields of a request are those its reference answer tests, protocol
names such as `mdns` included. A flipped list differs from the ranker's in one
to three of its 16 entries:

- The needed fields the list lacks take the places of those it holds, the
  best-ranked place first, in alphabetical order. If more are missing than
  listed, the rest take the places of the lowest-ranked entries the answer
  does not need, as in the `full` arm of the [list arms](list-arms.md).
- If fewer are missing than listed, the places left go to the ranker's next
  candidates, from its 17th on, that the answer does not need, again the best
  place first.

Every other entry, the sentence that says to use only the listed names, and
the rest of the prompt stay byte for byte. On `seenfield` this takes 459
fields out of the lists and puts 181 in; on `newfield`, 517 and 123. Over a
request's two prompts each needed field is listed exactly once.

These lists are an oracle: they are built from the reference answers, which
the protocol (Conditions) forbids for every list but those of the `full` arm,
and no score under them is a candidate system's. The gold-side script
`scripts/full_list_data.py` writes them to `data/field-lists/flipped.json`,
and `prepare --list-arm flipped` reads that file, so the prompt side still
imports no gold.

## The name snap

The snap changes a C4 answer to a ready request only when scoring found it
invalid because it uses a field name the frozen catalog lacks
(`unknown_field`). Each such name in the answer becomes one from the request's
own list. Only listed names with the same part before the first dot are
considered, or all 16 if none has it; a name without a dot is its own first
part. Of those the one at the smallest edit distance is taken (Levenshtein:
inserting, deleting or replacing one character costs 1, and letter case
counts), the better-ranked one on a tie. The scorer then reads the changed
answer as it reads any other: same parser, catalog, compiler, shortcut rules
and probes. An answer that is invalid for another reason after that stays
invalid. The snap works on copies: no committed answer, outcome or summary
changes. The protocol's rule that model answers are never edited (Claim
boundary) gives way for these copies and for nothing else.

When this rule was written it was known that the most frequent unknown name is
`udp.len` where the field is `udp.length`, and that by edit distance alone
`tcp.len` is nearer. Looking at the same protocol first makes the snap the
stronger rival. The rule by edit distance alone is scored too, shown and never
read. `scripts/name_snap.py` writes both to
`docs/results/list-consistency/name-snap.json`, for the base and SFT runs on
test and both field sets now, and for the new adapters' runs on the same three
sets once they are scored. Answers to flipped lists are not snapped.

## Runs

`<date>` is 2026-12-31, the day of this registration, whenever a prompt set is
made or a run sent. An outage re-run adds `-r2` before it.

| Row | `model_id` | Dev and test | `seenfield` and `newfield` | Flipped lists |
| --- | --- | --- | --- | --- |
| Base | `Qwen/Qwen3-1.7B` | | | `<set>-qwen3-1.7b-flip-<date>` |
| SFT, each seed | `qwen3-1.7b-sft-s<seed>` | | | `<set>-qwen3-1.7b-sft-s<seed>-flip-<date>` |
| List-consistent, each seed | `qwen3-1.7b-lcs-s<seed>` | `<split>-qwen3-1.7b-lcs-s<seed>-<date>` | `<set>-qwen3-1.7b-lcs-s<seed>-<date>` | `<set>-qwen3-1.7b-lcs-s<seed>-flip-<date>` |

`<seed>` is 17, 42 or 2026, `<split>` dev or test, `<set>` `seenfield` or
`newfield`. That is 26 runs and 5,576 requests: 120 on dev, 336 on test, 1,536
on the field sets as they stand and 3,584 on the flipped lists. The rows the
new ones are compared with are committed: the SFT runs of 2026-10-07 on test,
and the base and SFT runs of 2026-12-19 on the field sets.

- Prompts: six sets, C4 alone, made at one commit: dev, test and both field
  sets as they stand, and both field sets with flipped lists. The first four
  must be byte for byte the `C4.json` that `dev-qwen3-1.7b-2026-10-07`,
  `test-qwen3-1.7b-2026-10-07`, `seenfield-qwen3-1.7b-2026-12-19` and
  `newfield-qwen3-1.7b-2026-12-19` answered. All but dev's take an admission
  in `src/dfilterforge/held_out_freeze.json`, five in all, in a commit of its
  own pushed before the first request. For them the limit in
  `src/dfilterforge/held_out.py` goes from 33 to 38, in an earlier commit.
- Stack, settings, prices, call options and endpoint host are those of the
  [self-served note](self-served-runs.md). `modal/serve_vllm.py` gains the
  three adapter names and nothing else. Nominal caps: USD 0.05 for a dev pass,
  0.10 for any other.
- Image: the deploy must reuse the image of 2026-10-08, and every completed
  reply must carry `vllm-0.21.0-84f508c7`. If a deploy builds another image,
  nothing is sent until rows for that image are registered here.
- Order: the new adapters' dev passes, seeds 17, 42 and 2026; the gate; their
  test passes; each seed's `seenfield` and then `newfield`; the flipped sets,
  base first and then for each seed the SFT and the list-consistent adapter,
  each on `seenfield` and then `newfield`. A session may end between two runs,
  and a later one goes on from there.
- Gate: a new adapter's other passes are sent only if its dev pass settled
  every item with no think block in a reply, `/v1/models` lists the three SFT
  adapters and each new one whose training did not fail, its completed answers
  are not all one string, and at least 28 of its 40 answers parse under the C4
  contract, the base row's count on `dev-qwen3-1.7b-2026-10-07`. The first two
  hold its passes back for as long as they fail. The last two do so only until
  the maintainer has looked for a pipeline defect: a defect is fixed by a
  correction named here, under new run ids, and if there is none the passes
  are sent, whatever the dev answers showed. The gate reads no strong-exact
  outcome.
- Training: a run the platform stops is started again unchanged. A run that
  ends in an error of its own, or logs a loss or a gradient norm that is not
  finite, is a failure. (The recipe's logger leaves such a loss out of its
  mean, so it is the gradient norm that shows it.) A failure is reported and
  not run again, with these settings or others, and its adapter's passes are
  not run. Added later on 2026-12-31, before any run: a run is finished once
  its `run_manifest.json` is written, as ruled on 2026-12-27 for the
  [preference runs](preference-stage.md). What its process does after that is
  no part of it.
- Outages: as under Rules in the self-served note. A run lost after its `-r2`,
  or never sent, is not run. Nor is a run with a completed reply that lacks
  the fingerprint: it is not scored and not sent again. The reason goes to
  `docs/results/list-consistency/not-run.json`, and every reading that needs
  it is reported not run. Added later on 2026-12-31, before any request: a run
  that a session leaves unfinished, even without a completed answer, is
  resumed by the next one under its own id, and `-r2` is only for a changed
  endpoint host.
- Cost: about USD 8. The three trainings take 2.3 of it, what the SFT
  trainings cost; the requests are counted at the USD 1.03 per 1,000 measured
  on the baseline rows and the repair rounds. At the rate of the costliest
  session so far it is USD 14.

## Readings

`scripts/list_consistency.py` computes them from the scored runs. The terms:

- *Covered* requests are the 145 of `newfield` whose ranker's list holds every
  needed field.
- An answer has an *unknown name* if scoring gives it the error code
  `unknown_field`.
- An answer *uses* a field if a `field` of its typed IR is that name. An
  answer that parses as JSON is read even if scoring calls it malformed; any
  other answer, or none, uses no field.
- A model's *list effect* on one needed field of one request is 1 if it uses
  the field under the list that holds it and not under the other, -1 the other
  way round, and 0 otherwise. A case's effect is the mean over the needed
  fields of its two requests, and a row's the mean over the set's 128 cases:
  the share of needed fields used when listed, less the share used when not.
- *Snapped* rows have the changed answers' outcomes in place, by the rule that
  looks at the same protocol first.

SFT and LCS are the means over their three seeds.

| | Requests | Measure | Difference | Expected |
| --- | --- | --- | --- | --- |
| **1** | `newfield`, covered | strong exact | LCS - SFT | above 0 |
| **2** | `newfield`, both lists | list effect | LCS - SFT | above 0 |
| 3 | `newfield`, covered | answers with an unknown name | LCS - SFT | below 0 |
| 4 | `newfield`, covered | strong exact | LCS - snapped SFT | open |
| 5 | `newfield`, covered | strong exact | snapped LCS - snapped SFT | open |
| 6 | test, all 80 ready ones | strong exact | LCS - SFT | open |
| 7 | `seenfield`, both lists | list effect | LCS - SFT | open |
| 8 | `newfield`, both lists | list effect | SFT - base | below 0 |
| 9 | `seenfield`, both lists | list effect | SFT - base | below 0 |

1 is the primary reading of the consistent lists and 2 that of the flipped
ones; neither is corrected for the other. 3 to 7 are secondary and carry no
correction for their number, so one of them alone is weak evidence, and 1, 3,
4 and 5 read the same answers. 8 and 9 check, with the lists changed, what the
counts under What was known already suggest. They are no predictions.

Every difference is paired by case and taken seed by seed: a seed's new
adapter against the same seed's SFT adapter, and each SFT seed against base.
The estimator is the SFT headline's (Training rules, amended 2026-10-18), with
the three-seed mean inside each resample and the discordant cases counted on
the seed-averaged case differences; the covered requests use its ratio form
for a stratum. A difference reads as above or below 0 only if

- its interval excludes 0,
- at least 10 cases are discordant, and
- the rows do not overlap: each row of the one side lies above, or each lies
  below, every row of the other. Two equal rows overlap. A side has three
  rows, one a seed, and base is one row.

If only the last fails it reads "rows overlap, no conclusion", and otherwise
it is inconclusive. The first two are the rule of the field sets. The third is
stricter than their seed guard, which compares the two rows of one seed. The
interval comes from resampling cases and knows nothing of how far adapters of
one recipe lie apart. They can lie as far apart as the differences looked for
here: SFT seed 2026 gives an unknown name in 0.21 more of the covered requests
than seed 17, with an interval that excludes 0. If the lists made no
difference, the six adapters would be draws from one recipe, and the three new
ones would all lie above the three old ones one time in 20.

For three adapters that is strict. Reading 1, for one, needs each of the new
ones above 0.214, the best SFT row. So neither "inconclusive" nor "no
conclusion" means that the lists make no difference.

Readings 1 and 2 are taken again with each needed field's requests left out in
turn. If a reading above or below 0 does not stand without one of them, the
results name that field and say nothing about new fields in general. Eight of
the nine fields occur in the covered requests, `ip.len` in 56 of the 145;
without those 56, SFT minus base falls from +0.113 to +0.026 [-0.040, 0.100].

Some readings are on the covered requests alone, and 1 and 2 are taken again
without each field. The rules that a split by retrieval coverage and set B by
field are never read (Training rules; Field generalization) give way for these
and for nothing else.

## What each outcome would mean

| Reading 1 | Reading 2 | What may be said |
| --- | --- | --- |
| above 0 | above 0 | Trained on completed lists, the adapters follow the list more and answer more of these requests right. That is evidence that the incomplete lists are part of the cause, by the contradiction, by the names they left out or by another way the two sets differ (Limits). |
| above 0 | not | More right answers, not shown to come from following the list. |
| not | above 0 | The adapters follow the list more, which is not shown to give more right answers. |
| not | not | Completing the training lists is not shown to change either. Other candidate causes stay open: every target uses the same 22 fields, and 799 of the first set's 1,299 prompts, 792 of the new one's, list a field of `newfield` that no answer uses. |

"Not" is "inconclusive" or "rows overlap, no conclusion". A primary reading
below 0 is said first, and the table's "not shown" is then not said of it: for
1, completing the lists cost right answers on these requests; for 2, it made
the adapters follow the list less. If 1 or 2 is not run, the table is not used
and the other is reported alone. The other readings:

- 3 below 0: the new adapters write fewer unknown names, the habit the
  question is about. Above 0: they write more. Otherwise no change in it is
  shown, and the table speaks of right answers and list use alone.
- 4 above 0: the new training gives more right answers than the snap gives the
  old adapters. Below 0: fewer. Otherwise it is not shown to do more than the
  snap does. The snap can only raise strong exact, so 4 asks more than 1.
- 5 above 0: the new training gives right answers the snap does not. Below 0:
  it costs some once both sides have the snap. Otherwise it is not shown to
  add anything then.
- 6 above 0: the completed lists give more right answers on test. Below 0:
  they cost some. Otherwise no loss is shown, and the lower end of the
  interval is the largest loss left open.
- 7 above 0: the new adapters lean on the list more even for fields their
  training answers use. Below 0: less. Otherwise no change is shown there.
- 8 and 9 below 0: with the lists changed too, SFT follows the list less than
  base does, for fields its training answers never use (8) and for those they
  do (9). Above 0: more, against the counts under What was known. Otherwise
  neither is shown.

A list effect rises if a model uses listed fields more or missing ones less,
an answer that only asks for clarification included. The two uses are shown
beside 2, 7, 8 and 9, the abstentions with each row's outcomes, and the
results say which moved.

## Described, never read

- Each row's strong exact on every set; its counts by outcome with unknown
  names apart, split by whether the ranker's list holds every needed field;
  each row's own value and each seed's own difference on every reading that
  was run; and the covered requests of `newfield` by field.
- How many needed fields each row uses when they are listed and when they are
  not, under the ranker's lists and under the flipped ones, and each row's
  list effect.
- The snap: per row and set, how many answers it changes and what they become:
  right, a silent error, a shortcut, or invalid still. Strong exact can only
  rise with it, so that rise is no reading.

## Order

This registration comes first. Then the snap's script and its results; the
training set; the code of the flipped lists and of the readings, tested on
made-up outcomes; the prompt sets; their admissions. After the push the owner
runs the three trainings and then the passes. The snap's rule and readings 4
and 5 do not change once a snapped answer is scored, and no list, rule or
reading changes once the first training run has started. The gate's correction
of a pipeline defect is the one exception. A null result is published as
measured. Where this note is silent the committed scripts decide; where they
differ, this note holds.

## Limits

- One base model, one recipe, three adapters a side, one ranker and lists of
  16. The nine fields of `newfield` are few: the ranker lists five of them
  whenever they are needed and one, `data`, never. Its requests come from
  templates.
- The question came from the SFT adapters' answers to the 145 requests that
  readings 1, 3, 4 and 5 compare with. If chance made those answers look worse
  than the recipe is, the new adapters will look better for that alone.
- No list the new adapters are trained on lacks a field its row needs. The
  ranker's lists lack one for 111 of the 256 requests on `newfield`, 148 of
  the 256 on `seenfield` and 52 of the 80 on test, and the flipped lists for
  249 and 247. Readings 2, 6 and 7 ask the new adapters about a kind of list
  they never saw.
- Every field put into a ready row's list is one its answer uses. An adapter
  could learn that an entry unlike its neighbours is the answer, and flipped
  lists hold such entries too.
- The new adapters answer in other sessions than the rows they are compared
  with, on one image, and the base and SFT list effects pair the answers of
  two sessions. At temperature 0 a second pass of seed 2026 over the test
  prompts changed 33 of 448 answers and flipped none of the 40 ready C4 cases.
- A completed training list also loses its last entries, one to three of 16.
  In 16 rows a field of `newfield` is among them.
- A flipped list turns over all of a request's needed fields at once, so the
  effect on one field is measured while the others change too.
- The snap knows only what the list offers. It cannot repair a name that
  exists and is wrong.

## The snap's scores, 2026-12-31

From `docs/results/list-consistency/name-snap.json`, by the rule that looks at
the same protocol first. "Right" is strong exact, over a set's ready requests.

| Set and row | Answers changed | Right | Silent error | Invalid still | Right before and after |
| --- | --- | --- | --- | --- | --- |
| `newfield`, base | 16 | 0 | 11 | 5 | 10 and 10 of 256 |
| SFT 17 | 116 | 25 | 61 | 30 | 42 and 67 |
| SFT 42 | 158 | 26 | 62 | 70 | 30 and 56 |
| SFT 2026 | 152 | 25 | 55 | 72 | 29 and 54 |
| `seenfield`, base | 14 | 0 | 6 | 8 | 10 and 10 of 256 |
| SFT 17 | 0 | 0 | 0 | 0 | 252 and 252 |
| SFT 42 | 0 | 0 | 0 | 0 | 253 and 253 |
| SFT 2026 | 1 | 0 | 0 | 1 | 254 and 254 |
| test, base | 8 | 0 | 4 | 4 | 5 and 5 of 80 |
| SFT 17 | 11 | 1 | 5 | 5 | 27 and 28 |
| SFT 42 | 8 | 1 | 3 | 4 | 30 and 31 |
| SFT 2026 | 8 | 1 | 3 | 4 | 38 and 39 |

- On the 145 covered requests of `newfield` the three SFT rows go from 31, 23
  and 25 right answers to 50, 41 and 45, and base stays at 10. For reading 4
  to be above 0 each new adapter needs more than 50, for reading 1 more than
  31.
- Of the 426 SFT answers changed on `newfield`, 76 become right and 178 a
  silent error: an answer that was refused before it ran now runs and returns
  the wrong packets.
- By edit distance alone 47 of the 426 become right.

None of this is a reading. The two that use the snap wait for the new adapters.
(Read on 2027-01-02; they are under [Result](#result-2027-01-02).)

## Result, 2027-01-02

The three trainings and the 26 runs of 2027-01-01 are complete, so all nine
readings are taken ([session](self-served-runs.md#list-consistency-rows)). As
a design the study is post hoc (What was known); its readings were fixed before
the new answers existed. The tables quote
[`reading.json`](../results/list-consistency/reading.json), and the one on the
snap [`name-snap.json`](../results/list-consistency/name-snap.json). The first
is written by `scripts/list_consistency.py`, which was committed before the
first training run and has not changed since. Three numbers in a cell are seeds
17, 42 and 2026.

**Both primary readings are above 0.** In the words registered for that
outcome: trained on completed lists, the adapters follow the list more and
answer more of these requests right. That is evidence that the incomplete lists
are part of the cause, by the contradiction, by the names they left out or by
another way the two sets differ.

**The same training costs right answers elsewhere.** Reading 6, a secondary one,
is below 0: the completed lists cost some on the frozen test. Described below,
the loss lies where the list lacks a needed field that training had taught, and
`seenfield` shows it too. It is a trade. No registered row changes, and the SFT
rows stay the headline.

| | Reads | Difference [95% case bootstrap] | Cases up / down | Rows, seeds 17, 42 and 2026 | Against |
| --- | --- | --- | ---: | --- | --- |
| **1** | **above 0** | +0.211 [0.142, 0.280] | 39 / 1 | LCS 0.421, 0.372, 0.386 | SFT 0.214, 0.159, 0.172 |
| **2** | **above 0** | +0.249 [0.202, 0.289] | 98 / 22 | LCS 0.436, 0.480, 0.503 | SFT 0.253, 0.205, 0.214 |
| 3 | below 0 | -0.497 [-0.571, -0.425] | 0 / 71 | LCS 0.062, 0.055, 0.028 | SFT 0.421, 0.586, 0.628 |
| 4 | above 0 | +0.080 [0.025, 0.138] | 23 / 10 | LCS 0.421, 0.372, 0.386 | snapped SFT 0.345, 0.283, 0.310 |
| 5 | above 0 | +0.097 [0.044, 0.152] | 25 / 8 | snapped LCS 0.441, 0.393, 0.393 | snapped SFT 0.345, 0.283, 0.310 |
| 6 | below 0 | -0.125 [-0.196, -0.054] | 5 / 19 | LCS 0.288, 0.300, 0.225 | SFT 0.338, 0.375, 0.475 |
| 7 | above 0 | +0.597 [0.556, 0.642] | 126 / 0 | LCS 0.641, 0.572, 0.635 | SFT 0.008, 0.015, 0.035 |
| 8 | below 0 | -0.400 [-0.444, -0.356] | 6 / 117 | SFT 0.253, 0.205, 0.214 | base 0.624 |
| 9 | below 0 | -0.680 [-0.720, -0.638] | 0 / 128 | SFT 0.008, 0.015, 0.035 | base 0.699 |

1 and 2 rest on no single field: each stays above 0 with any one field's
requests left out. The lowest values are +0.137 [0.078, 0.195] for 1, without
`udp.length`, and +0.171 [0.116, 0.220] for 2, without `ip.len`.

Each seed's own difference:

| | Seed 17 | Seed 42 | Seed 2026 |
| --- | --- | --- | --- |
| 1 | +0.207 [0.124, 0.296] | +0.214 [0.130, 0.288] | +0.214 [0.130, 0.295] |
| 2 | +0.184 [0.119, 0.243] | +0.275 [0.217, 0.323] | +0.288 [0.235, 0.333] |
| 3 | -0.359 [-0.458, -0.270] | -0.531 [-0.614, -0.446] | -0.600 [-0.685, -0.513] |
| 4 | +0.076 [0.013, 0.147] | +0.090 [0.015, 0.168] | +0.076 [0.000, 0.143] |
| 5 | +0.097 [0.038, 0.159] | +0.110 [0.038, 0.189] | +0.083 [0.007, 0.154] |
| 6 | -0.050 [-0.163, 0.050] | -0.075 [-0.163, 0.013] | -0.250 [-0.350, -0.138] |
| 7 | +0.633 [0.587, 0.679] | +0.557 [0.508, 0.611] | +0.601 [0.557, 0.645] |
| 8 | -0.371 [-0.421, -0.324] | -0.419 [-0.466, -0.372] | -0.410 [-0.454, -0.364] |
| 9 | -0.691 [-0.730, -0.647] | -0.684 [-0.727, -0.641] | -0.665 [-0.706, -0.621] |

What moved in the list effects:

| | Use when listed | Cases up / down | Use when not listed | Cases up / down |
| --- | --- | ---: | --- | ---: |
| 2 | +0.274 [0.238, 0.309] | 111 / 4 | +0.025 [-0.027, 0.080] | 59 / 59 |
| 7 | -0.003 [-0.007, 0.001] | 1 / 5 | -0.600 [-0.645, -0.559] | 0 / 126 |
| 8 | -0.114 [-0.167, -0.064] | 41 / 75 | +0.286 [0.248, 0.321] | 110 / 3 |
| 9 | +0.257 [0.219, 0.298] | 89 / 0 | +0.937 [0.921, 0.953] | 128 / 0 |

- Reading 2 rises because the new adapters use listed new fields more. Their
  use of new fields that the list lacks is not shown to have moved on average.
  By field, looked up afterwards, it fell for some (`ip.len`, from 0.91 to 0.11
  of the requests that need it) and rose for others (`dns.flags`, from 0.21 to
  0.87).
- Reading 7 rises for the other reason. Trained fields were used nearly always
  when listed and still are. When the list lacks them the new adapters use them
  much less.
- Readings 8 and 9 say with the lists changed what the counts under What was
  known suggest: SFT follows the list less than base does, for new fields and
  for trained ones. The new adapters stand between the two.
- Reading 3: on the covered requests the new adapters write a name the catalog
  lacks in 9, 8 and 4 of 145 answers, where the SFT adapters did in 61, 85 and
  91.
- Readings 4 and 5: the new training gives 61, 54 and 56 right answers there
  and the snap gives the SFT adapters 50, 41 and 45. With the new answers
  snapped too it is 64, 57 and 57. Both readings are secondary, and they stand
  less firmly than 1: looked up afterwards, without the requests of `mdns`
  neither reads above 0, and without those of `udp.port` 4 does not.
- Reading 6: the seeds lose 0.050, 0.075 and 0.250, and only the last interval
  excludes 0. Seed 2026 had been the best SFT row on test and is the lowest new
  one.

### Described, not read

Outcomes of every ready request under the ranker's lists, split by whether the
list holds every needed field. On dev, 24 ready requests, SFT has 5, 4 and 6
right and LCS 4, 3 and 5.

| Ready requests | Adapters | Right | Silent error | Unknown name | Invalid otherwise | Malformed | Abstained |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `newfield`, covered, 145 | SFT | 31 / 23 / 25 | 48 / 33 / 25 | 61 / 85 / 91 | 0 / 1 / 3 | 5 / 3 / 1 | 0 / 0 / 0 |
| `newfield`, covered, 145 | LCS | 61 / 54 / 56 | 66 / 73 / 78 | 9 / 8 / 4 | 0 / 1 / 1 | 9 / 9 / 6 | 0 / 0 / 0 |
| `newfield`, not covered, 111 | SFT | 11 / 7 / 4 | 25 / 14 / 17 | 55 / 73 / 61 | 0 / 5 / 2 | 4 / 3 / 6 | 16 / 9 / 21 |
| `newfield`, not covered, 111 | LCS | 12 / 5 / 10 | 21 / 45 / 49 | 43 / 35 / 24 | 5 / 3 / 3 | 4 / 12 / 18 | 26 / 11 / 7 |
| `seenfield`, covered, 108 | SFT | 105 / 108 / 108 | 3 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| `seenfield`, covered, 108 | LCS | 107 / 108 / 107 | 1 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 1 | 0 / 0 / 0 | 0 / 0 / 0 |
| `seenfield`, not covered, 148 | SFT | 147 / 145 / 146 | 1 / 2 / 1 | 0 / 0 / 1 | 0 / 0 / 0 | 0 / 1 / 0 | 0 / 0 / 0 |
| `seenfield`, not covered, 148 | LCS | 51 / 51 / 48 | 19 / 19 / 28 | 62 / 61 / 46 | 16 / 16 / 25 | 0 / 1 / 1 | 0 / 0 / 0 |
| test, covered, 28 | SFT | 12 / 11 / 16 | 13 / 9 / 8 | 2 / 4 / 2 | 0 / 0 / 0 | 1 / 4 / 2 | 0 / 0 / 0 |
| test, covered, 28 | LCS | 14 / 14 / 11 | 10 / 11 / 14 | 1 / 1 / 3 | 3 / 1 / 0 | 0 / 1 / 0 | 0 / 0 / 0 |
| test, not covered, 52 | SFT | 15 / 19 / 22 | 19 / 23 / 17 | 9 / 4 / 6 | 2 / 4 / 3 | 1 / 2 / 1 | 6 / 0 / 3 |
| test, not covered, 52 | LCS | 9 / 10 / 7 | 16 / 19 / 20 | 18 / 11 / 16 | 4 / 6 / 4 | 2 / 5 / 2 | 3 / 1 / 3 |

The gain sits where the list holds the new fields, the losses where it lacks a
trained one. Over a whole set, unknown names fall on `newfield` alone: on
`seenfield` they go from 0, 0 and 1 of 256 answers to 62, 61 and 46, all where
the list lacks a needed field, and on test from 11, 8 and 8 of 80 to 19, 12 and
19. On the covered requests of `newfield` more than the right answers rises:
over the three seeds they go from 79 to 171 and the silent errors from 106 to
217, so of the answers that run about the same share is right as before, 0.44
against 0.43.

Under the flipped lists, an oracle and no candidate system's score, `newfield`
has 38, 23 and 30 of 256 right for SFT and 20, 17 and 17 for LCS (base 2), and
`seenfield` 247, 244 and 234 for SFT and 72, 90 and 65 for LCS (base 1).
Abstentions do not carry the list effects: on `newfield` SFT only asks in 17, 11
and 25 answers to the flipped lists and LCS in 25, 16 and 11, near their counts
above; base never does, and on `seenfield` no row does.

Needed fields used, by the list that was shown:

| Needed fields used | Base | SFT | LCS |
| --- | ---: | ---: | ---: |
| `newfield`, in the ranker's list, of 517 | 327 | 328 / 223 / 211 | 427 / 418 / 431 |
| `newfield`, in the flipped list, of 123 | 83 | 81 / 85 / 79 | 89 / 91 / 91 |
| `newfield`, not in the ranker's list, of 123 | 0 | 26 / 26 / 8 | 17 / 12 / 19 |
| `newfield`, not in the flipped list, of 517 | 12 | 225 / 155 / 150 | 224 / 191 / 184 |
| `seenfield`, in the ranker's list, of 459 | 332 | 459 / 458 / 459 | 459 / 459 / 457 |
| `seenfield`, in the flipped list, of 181 | 141 | 181 / 180 / 181 | 179 / 180 / 179 |
| `seenfield`, not in the ranker's list, of 181 | 1 | 181 / 179 / 180 | 61 / 63 / 62 |
| `seenfield`, not in the flipped list, of 459 | 28 | 453 / 449 / 439 | 167 / 209 / 165 |

The covered requests of `newfield` by field, a request counted under each of
its fields (`data` is never listed):

| Field | Covered requests | Right, SFT | Right, LCS | Unknown name, SFT | Unknown name, LCS |
| --- | ---: | ---: | ---: | ---: | ---: |
| `tcp.flags` | 88 | 14 / 8 / 7 | 23 / 21 / 21 | 42 / 57 / 63 | 9 / 7 / 3 |
| `ip.len` | 56 | 20 / 16 / 18 | 36 / 30 / 31 | 20 / 27 / 29 | 2 / 3 / 1 |
| `dns.flags` | 46 | 5 / 1 / 2 | 6 / 6 / 6 | 16 / 31 / 37 | 2 / 1 / 0 |
| `udp.length` | 43 | 1 / 0 / 0 | 19 / 17 / 15 | 37 / 43 / 43 | 2 / 3 / 2 |
| `udp.port` | 42 | 9 / 4 / 5 | 14 / 14 / 15 | 19 / 25 / 27 | 1 / 1 / 0 |
| `tcp.flags.push` | 31 | 14 / 10 / 11 | 19 / 18 / 20 | 11 / 15 / 16 | 3 / 2 / 1 |
| `frame.len` | 25 | 7 / 10 / 8 | 17 / 15 / 14 | 11 / 12 / 9 | 2 / 3 / 1 |
| `mdns` | 20 | 1 / 2 / 4 | 9 / 7 / 9 | 3 / 6 / 8 | 0 / 0 / 0 |

The snap on the new adapters' answers, by the rule that looks at the same
protocol first:

| Set and row | Answers changed | Right | Silent error | Invalid still | Right before and after |
| --- | --- | --- | --- | --- | --- |
| `newfield`, LCS 17 | 52 | 5 | 32 | 15 | 73 and 78 of 256 |
| LCS 42 | 43 | 5 | 20 | 18 | 59 and 64 |
| LCS 2026 | 28 | 3 | 14 | 11 | 66 and 69 |
| `seenfield`, LCS 17 | 62 | 0 | 26 | 36 | 158 and 158 of 256 |
| LCS 42 | 61 | 0 | 28 | 33 | 159 and 159 |
| LCS 2026 | 46 | 1 | 26 | 19 | 155 and 156 |
| test, LCS 17 | 19 | 0 | 8 | 11 | 23 and 23 of 80 |
| LCS 42 | 12 | 1 | 3 | 8 | 24 and 25 |
| LCS 2026 | 19 | 2 | 5 | 12 | 18 and 20 |

By edit distance alone the snap makes as many of these answers right, row by
row.

### Looked up after the scores were known

Named nowhere before the runs. They decide nothing.

- Over the 592 ready requests of the three sets together, SFT has 321, 313 and
  321 right answers, the snapped SFT rows 347, 340 and 347, and LCS 254, 242
  and 239. The sum weighs each set by its size and stands for no real mix of
  requests. In the same order the silent errors are 109, 81 and 68; 175, 146
  and 126; and 133, 167 and 189.
- Of the SFT adapters' 237 answers with an unknown name on the covered requests
  of `newfield`, the same seed's new adapter answers 74 right and 125 with a
  silent error; 23 are invalid and 15 malformed.
- 156 of the new adapters' 217 silent errors on the covered requests of
  `newfield` compare `dns.flags` or `tcp.flags`, whole flags words, with 0 or 1,
  and so do 47 of the SFT adapters' 106. For all but one of these 203 answers
  the request gives the word's value in hexadecimal, which no training request
  does, and the reference filter compares the same word with it: in that
  comparison the name is right and the value is wrong, and some of these answers
  err elsewhere too. On the 80 covered requests with a hexadecimal value the
  silent errors go from 55 to 157 over the three seeds, on the other 65 from 51
  to 60.
- The same comparison stands in 46 of the new adapters' 171 right answers on
  those 145 requests and in 18 of the SFT adapters' 79. No reference filter
  compares either word with 0 or 1, so these agree with the labels although the
  value is wrong. Right answers that test the reference filter's own predicates
  go from 40 to 97 of 435.

### Limits of the result

Those above hold. Three more:

- The base row lost three replies under the flipped lists of `seenfield`, and a
  lost reply uses no field. Had they been answered, reading 9 could have moved
  by at most 0.012.
- The completed lists differ from the first ones in more than one way at once:
  no target breaks the prompt's rule any more, 842 names were added, and as many
  entries left, the lowest-ranked ones the filter does not test. Nothing here
  tells these apart.
- Base's place depends on how an answer without a stored typed IR counts: 366 of
  its 1,024 answers to the two sets are malformed or lost, and scoring stored
  none for those. If such an answer counts as using no field, the list effects
  of base, SFT and LCS are 0.470, 0.220 and 0.454 on `newfield` and 0.383, 0.020
  and 0.617 on `seenfield`: SFT stays lowest on both, and LCS no longer stands
  below base on `seenfield`. Over the answers that have one, base stays highest
  on both.
