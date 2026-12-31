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

None of this is a reading. The two that use the snap wait for the new
adapters.
