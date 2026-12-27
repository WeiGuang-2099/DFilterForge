# Preference stage

## Question

Does preference training on the verifier's own labels add anything to the
1.7B SFT adapters? Each seed's SFT adapter samples answers to training
prompts it never saw, pinned tshark labels them on train-only probes, and
two arms train from that adapter on the same pairs: DPO, and a control
that continues SFT on the pairs' chosen answers alone, matched on
optimizer steps, effective batch and chosen tokens. Three seeds each; the
reading is DPO minus control on test C4 strong exact. The same samples
measure, without funding GRPO, how often eight answers to one prompt
disagree, the signal GRPO would learn from. The protocol's Preference
stage section makes this note part of the protocol. Both were written on
2026-12-10, before any preference-stage request. Where this note
restates the protocol, the protocol holds. (Amended 2026-12-23, still
before any such request: a second pool of reworded requests and a
secondary reading; see [Reworded
requests](#reworded-requests-amendment-of-2026-12-23). Both of its pilots
failed on 2026-12-25, so there is no second pool and no secondary reading,
and the stage runs as registered on 2026-12-10, with the two changes that
[Results and corrections](#results-and-corrections) dates to that day. The
first sampling followed the same day and left every seed under 100 pairs. The
registered fallback, on 2026-12-26, gave every seed enough, and the six
training runs finished on 2026-12-27. Their adapters answered the test set
that evening, and the reading is a loss: DPO did worse than its control.)

## When this was written

On 2026-12-10 no preference-stage request had been sent, and no sample,
pair or preference-stage adapter existed; the pool's rows existed only as
the free dry run's labels (Pool). Every test score in the repository was
public:

- the four hosted rows, the A/A pair and the hosted repair round, in the
  [locked test result](../results/locked-test-v1.md);
- the base row and the three SFT seeds, in the [SFT
  headline](../results/sft-v1/headline.json): test C4 strong exact of
  0.063 for the base row and 0.338, 0.375 and 0.475 for seeds 17, 42 and
  2026, whose mean of 0.396 reads as a gain over base; and their
  descriptive analyses, in
  [`analysis.json`](../results/sft-v1/analysis.json);
- seed 2026's second test pass, in its [pair
  report](evidence/aa-test-qwen3-1.7b-sft-s2026-2026-10-07.json);
- the schema and few-shot rows, in the [baseline
  ladder](../results/sft-v1/ladder.json);
- the 1.7B repair round, in its
  [pool](../results/repair-pool/test-qwen3-1.7b-sft.json);
- the judge study, in its [table](../results/judge-v2/table.json);
- verifier v1's replay of the Reel pool's test answers, in the
  [exhibits](evidence/web/exhibits.json).

So the whole stage was designed after them. Its frame is older: since
2026-09-15, before any test request, the protocol has named
verifier-labelled DPO against a continued-SFT control matched on
optimizer steps and tokens, three seeds each, and the GRPO gate (Models,
Training rules). The protocol's amendment of 2026-10-18 says the
descriptive analyses "describe; they decide nothing", and that no "later
design choice changes because of them". No pool rule, pair rule, recipe
value or reading of this stage was chosen because of an SFT test
failure. The pool reads the dev and test gold only to keep its keys,
frames and wordings out, as v1's builder does, and no dev or test
prompt, answer or card becomes a sample or a pair. No pool rule,
sampling setting, pair rule or recipe value was computed from a test
answer or outcome, with one exception: the self-check (Sampling), which
decides only whether sampling starts. Its parse tolerance comes from the
answers that stopped parsing between seed 2026's two served test passes
(owner ruling of 2026-12-10), and its byte threshold was set beside
their agreement. Neither reads a score, label or pair of this stage, and
neither is a noise bound on any reading. One more choice was made with
public test figures in view. The pair rule prefers a silent-wrong
rejected answer (Pairs) because it is the failure only the verifier's
frames catch: it compiles and runs, and only the probes show it wrong
(protocol, Metrics). It is also the commonest failure of the SFT seeds'
ready test C4 answers, which was public.

Three parts do read test scores. The seed guard (R2) was added because,
in the committed SFT rows, one seed of one recipe reads as a gain over
another under the registered rule ([seed-pair
readings](evidence/dpo-power.json)). It only makes the reading more
conservative: it can turn a gain or a loss into no conclusion, never the
reverse, and it changes no data, prompt, checkpoint, seed or recipe. The
power figures (R3) are simulated from the committed base and SFT rows.
The memorisation ladder's test rung (R7; Described, never read) cuts the
published test C4 outcomes of the SFT seeds' 2026-10-07 runs by
predicate count, a cut chosen on 2026-12-10 that no committed analysis
holds; it describes and decides nothing. All three are labelled post hoc
wherever they are shown.

## Decisions

The owner ruled R1 to R11 on 2026-12-10, each as recommended, and the
same evening let the self-check's parse count fall by up to 4 (R6),
where the recommendation let it fall by none. The owner's other rulings
of that day concern operations and a separate held-out set, to be
registered on its own before its first request. Each ruling below says
what it rules out.

- R1, the form: this note, the protocol's Preference stage section and
  the self-served note's Preference stage rows, merged in one pull
  request before any preference-stage request. Rejected: amending
  Training rules alone, which would leave the pool, the pairs and the
  reading to code written later.
- R2, the seed guard on the primary reading (Rows and reading).
  Rejected: the registered rule alone, with a note that its interval
  leaves the training seeds' spread out; requiring the mean to exceed
  that spread; and a rerun-noise bound from seed 2026's second pass,
  which flipped none of the 40 ready C4 cases and so bounds nothing.
- R3, the power figures in a committed script and its JSON, which CI
  rebuilds (Power). Rejected: a one-off script outside CI, and an
  analytic approximation alone.
- R4, the pool's frame rule, its needs_clarification cap and its budget
  (Pool). Rejected: `v1_frames` without the cap, which at the budget that
  reaches about 1,000 rows, 4,500, keeps 359 needs_clarification rows of
  1,065, about a third, where v1 has 211 of 1,299; and a frame rule that
  also drops needs_clarification rows, against v1's ready rows (the scope
  of the builder's `dev_test_frames`) or against all of v1's rows. The
  share enters the gate's denominator and sets both arms' training mix: a
  needs_clarification pair rejects an answer that did not ask or asked
  for the wrong slot, which pushes DPO toward asking, and the control
  feels no such push. Dropping those rows by frames their request leaves
  open removes them for a reason their label never sees and skews which
  slots stay: against all of v1's rows, 8 of the 41 rows with the
  protocol slot open would stay at B = 6,000
  ([`dry-run.json`](evidence/pool-v1/dry-run.json)).
- R5, no paraphrase: no model rewrites the pool's requests. Rejected: a
  hosted teacher's paraphrase, which needs a new model-calling module
  under its own isolation contract, a check that each rewrite keeps its
  intent, and one more owner session before sampling. A paraphrased pool
  would be registered on its own. (Registered 2026-12-23 beside this
  pool: R12. Its pilots failed, so it was never built.)
- R6, one sampling session for the three seeds with a self-check in the
  sampling function (Sampling), and the 100-pair floor with its fallback
  (Pairs). Rejected: sampling seed 17 first and the other two in a later
  session, after reading its histogram; and a self-check whose parse
  count may not fall at all, which at the rate of seed 2026's two served
  test passes would end the stage about two times in three with no
  defect.
- R7, the memorisation ladder decoded offline in the sampling function,
  marked as a second inference path, with no test prompt on it, and
  reported by predicate count (Described, never read). Rejected: decoding
  every training prompt through the server, thousands of requests over
  several hours of an owner session, or a served subsample of them.
- R8, C4 alone for the six new rows, on new prepares whose `C4.json`
  files are byte for byte those of 2026-10-07, the test one admitted in
  the freeze record (self-served note, Preference stage rows). Rejected:
  all four conditions, 3,648 requests over two or three sessions instead
  of 912 in one. The rows' C1 to C3 are left for a later registration.
- R9, the two recipes (Training). Rejected: the values of TRL's LoRA
  example for DPO (`trl/scripts/dpo.py`), a learning rate of 5e-6 over
  1,000 steps, where a seed here takes about 20 to 140 steps: three
  epochs over its 100 to about 750 pairs, one at most per paired-pool
  row, at a batch of 16.
- R10, the GRPO gate's reading (GRPO gate). Rejected: the point estimate
  against 30 percent, which the first paragraph of Training rules
  implies.
- R11, the serving-image rule (self-served note, Preference stage rows).
  Rejected: running base, SFT and the six new rows again in all four
  conditions on a new image.

## Pool

The pool's builder imports `scripts/train_data.py` and changes nothing in
it. It labels candidates 0 to 8,399 of sampler seed 1, numbered from 0 as
v1's are, on the three train probes with v1's tools, so the gate's seen
keys, which drop a repeated canonical key, continue from v1's as they did
in the dry run below. It keeps the rows of candidates 2,400 to 8,399, a
budget B of 6,000 past v1's 2,400, under these rules:

- every v1 drop rule, in v1's order: `compile`, `dev_test_key`,
  `duplicate_key`, `shortcut`, `dev_test_text`, `degenerate` and
  `dev_test_frames`. The 8-word rule (`dev_test_text`) holds against dev
  and test requests and not against v1's, so the pool reuses v1's
  handwritten wordings in new compositions: "seen wordings, unseen
  compositions";
- `v1_frames`, after them: a ready row whose frames on the three train
  probes equal those of any of v1's ready rows (615 distinct frame sets)
  is dropped.

needs_clarification rows are not dropped by `v1_frames`, though every v1
rule above, `degenerate` and `dev_test_frames` included, applies to them
as to every candidate. The generator labels the whole composition it
drew and then opens one slot in the request, so such a row's frames
belong to a composition its request leaves partly open; its target asks
for that slot, and its reward reads only its status and missing slot.
Instead, of the needs_clarification rows the rules keep, floor(ready x
211 / 1,088) stay, with ready the pool's ready rows and 211 and 1,088
v1's counts. `random.Random(17).sample` draws them from those rows in
candidate order, over the whole range and before the split, not the
first ones by candidate number.

The split groups the kept rows by their frames on the three train
probes, sorts the groups by those frames, shuffles them with a second
`random.Random(17)`, and gives groups in that order to the paired pool
until it holds at least 70 percent of the rows. The other groups are the
held-out slice. Pairs and the gate read the paired pool. The SFT
adapters answer the held-out slice as they do the paired pool, for the
histograms and the memorisation ladder, but it enters no pair, training
run or gate, so no adapter of this stage trains on it. Reading the DPO
and control adapters on it would be registered before its first request.

A free CPU dry run fixed the rule and the budget:
[`dry_run.py`](evidence/pool-v1/dry_run.py) counted the builder's output
over 10,400 candidates of sampler seed 1, after checking that its first
1,299 rows are v1's byte for byte, into
[`dry-run.json`](evidence/pool-v1/dry-run.json) and
[`dry-run-manifest.json`](evidence/pool-v1/dry-run-manifest.json). At
B = 6,000 it counts 897 ready rows and 452 needs_clarification rows under
`v1_frames`, so the cap is 173 and the pool about 1,070 rows. 6,000 is
the smallest budget, in steps of 500, at which the capped pool reaches
1,000 rows; 5,500 gives 998. None of the dry run's 3,114 rows past v1
repeats a v1 request, canonical key or filter, and 1,344 of the 1,349
rows before the cap at B = 6,000 share an 8-word run with a v1 request.
The dry run's rows are not the pool. The builder writes the pool under
`data/train/pool-v1/`; its counts before the cap must equal the dry
run's at B = 6,000, and a difference stops the stage until a correction
named here explains it. The leak tests of `tests/test_train_split.py`
extend to the pool.

## Sampling

A Modal function samples one seed. It runs vLLM 0.21.0's offline engine
on one L4 in bf16, with Qwen/Qwen3-1.7B at the revision
`training/train_sft.py` pins and the seed's SFT adapter loaded as a LoRA
adapter of rank 16: the self-served stack's GPU type, dtype, vLLM version
and model revision, without its server. It is a second inference path,
and every place that shows its answers says so.

- Prompts: for a v1 row, its prompt in `data/train/v1/sft.jsonl.gz`; for
  a pool row, the prompt `scripts/sft_dataset.py` builds the same way,
  the C4 request scoring's prepare would build, with the same system
  prompt, the two user assumptions and the top-16 retrieval. The function
  renders each with the pinned tokenizer's chat template and passes
  `enable_thinking=False` explicitly, as `render_prompt` in
  `training/train_sft.py` does: an offline engine has no server default
  to fall back on.
- Settings: 8 samples per prompt at temperature 0.8 and top_p 1.0, with
  no top-k, min-p or repetition penalty; the function passes its sampling
  parameters explicitly, so the defaults in the model's
  `generation_config.json` do not apply. At most 2,048 output tokens and
  JSON mode, as the served rows decode. Each request carries a sampling
  seed that the code fixes and the output records. Batched GPU sampling
  is not bitwise reproducible, so the committed samples, not a rerun, are
  the record.
- Self-check, before any sample: the function answers the 40 C4 prompts
  of the committed dev prepare `dev-qwen3-1.7b-2026-10-07` greedily
  (temperature 0, on the same path with the same settings) and compares
  them with its seed's committed served dev C4 answers, those of
  `dev-qwen3-1.7b-sft-s<seed>-2026-10-07`. It stops before sampling
  unless at most 4 fewer of its 40 answers parse under the C4 contract
  than of the served answers, no answer holds a think block, its
  answers are not all one string, and at least 32 of the 40 equal the
  served answer byte for byte (80 percent). For scale, seed 2026's two
  served test passes, weeks apart on one stack, differed in 33 of 448
  answers; 5 of those stopped parsing, 1 of them among the 112 C4
  answers, and none started ([pair
  report](evidence/aa-test-qwen3-1.7b-sft-s2026-2026-10-07.json); the
  [self-served note](self-served-runs.md), Seed 2026's test pass, sent
  twice). At about 1 percent an answer, a seed's parse count over 40
  answers falls about one time in three. One stopped seed ends the stage,
  so a check that stopped on any fall would end it about two times in
  three with no defect. An offline batch may differ more. The parse count
  may therefore fall by up to 4 (owner ruling of 2026-12-10), counted
  net: an answer that starts parsing offsets one that stops. The
  tolerance gates only whether sampling starts. It is not a noise bound
  on any reading, and seed 2026's second pass still sets none (protocol,
  Training rules, amended 2026-10-20). The check catches a wrong template,
  thinking left on or a broken parser; it does not show that the two
  paths are equivalent. Its 40 answers are never samples and never enter
  a pair. A seed that fails it is not sampled until a correction named
  here fixes a defect the maintainer finds in the pipeline. If the
  maintainer finds none, no threshold changes and no fallback runs: that
  seed is not sampled, no preference adapter is trained for any seed, the
  primary reading is reported not run, and the stage ends at SFT. The
  failing check's answers are published, and every sample drawn is
  labelled and published; the histograms and the gate read the first
  sampling as registered, and the gate's reading is reported not run if a
  seed has no first sampling.
- Memorisation ladder: the same function decodes every v1 and pool
  prompt once greedily, with the same settings at temperature 0, for the
  memorisation ladder (Described, never read). No test prompt is decoded
  on this path.
- Session: one detached session samples the three seeds. The first
  seed's function starts alone and fills the weight cache before the
  other two start, and each writes only its own directory. A seed's
  function that the platform stops, by a preemption, a timeout or a lost
  container, runs again from scratch, unchanged, in a later session; its
  partial output is never read.
- Fallback: if any seed has fewer than 100 pairs (Pairs), the three seeds
  are sampled again in a second session at temperature 1.0 with 16
  samples per prompt, every other setting and the self-check unchanged.
  The gate, the histograms and the memorisation ladder keep reading the
  first sampling.

## Labels and the verifier

A train-probe scorer, a new module under its own gold-isolation
contract, scores each sample against its row with the scorer's parser
and outcome rules (protocol, Metrics), on the three train probes that
label `data/train/v1`: seeds 7001 to 7003, `PROBES` in
`scripts/train_data.py`. Each is a benchmark capture followed by the
33-packet witness tail of `dfilterforge.witnesses`. That is verifier v2,
the verifier of every published score.

- Ready rows: a sample passes when it is strong exact: it compiles
  against the frozen catalog, pinned tshark 4.6.8 selects exactly the
  row's labelled frames on all three probes, and no shortcut rule hits,
  read against the row's request. Every other outcome fails and keeps its
  name: silent-wrong, shortcut, invalid, abstained or malformed.
- needs_clarification rows: a sample passes when its status is
  needs_clarification and its `missing_slots`, as a set, equal the row's
  one slot. That is stricter than the protocol's slot match, which needs
  one gold slot named, so an answer that names every slot does not pass.
  Its question is not read, and no frame is: a ready answer, a
  not_expressible answer, the wrong slots or an answer that does not
  parse fails.
- Verifier v1: each ready sample also runs on the same three probes cut
  before the witness tail, as `dfilterforge.witness_replay` cuts the test
  probes. Per seed, the count of ready samples v1 accepts and v2 rejects
  is reported. v1 labels nothing.
- Audit probes: three more probes, seeds 7004 to 7006, are built as the
  train probes are, with clients no other probe has, and the leak tests
  extend to them. After pairing, the chosen answer of each ready pair runs
  on them against the frames its row's gold IR selects there, and the
  count of chosen answers they reject is reported per seed. They label no
  pair, reward or gate and drop nothing.

## Pairs

Per seed, from the paired pool alone. A row's group is its samples of
one sampling, 8, or 16 in the fallback, numbered in the order the engine
returns them.

- A row gives one pair when, among its samples that finished with
  `stop`, at least one passes and at least one fails. The chosen is the
  lowest-numbered passing one; the rejected is the lowest-numbered
  silent-wrong one, else the lowest-numbered other failing one (When this
  was written says why silent-wrong comes first). A sample
  cut at the 2,048-token cap (finish reason `length`) is never chosen or
  rejected. A row with no such two gives no pair.
- The pair's prompt is the rendered prompt the sampler used; its chosen
  and rejected answers are the samples' text verbatim, each ended in
  training by the stop token, as SFT ends its targets.
- Each seed needs at least 100 pairs. If any seed has fewer, the fallback
  under Sampling runs, and every seed's pairs come from it. If a seed
  still has fewer than 100, no preference adapter is trained for any
  seed; the histograms and the gate are published, and the stage ends at
  SFT.
- Reading the samples, the histograms, the gate or the pairs changes no
  setting of this stage. The fallback is the only change a sampling
  result may trigger.

## Training

| | DPO | Control |
| --- | --- | --- |
| Start | the seed's SFT adapter, trainable: LoRA r 16, alpha 32, every attention and MLP projection | the same |
| Reference | a frozen copy of the start, TRL's `ref` adapter | none |
| Data | the seed's pairs: prompt, chosen, rejected | the same pairs' prompts and chosen answers |
| Loss | DPO, sigmoid, beta 0.1 | cross-entropy on the chosen tokens only |
| Learning rate | 5e-5 | 2e-4, SFT's |
| Schedule | cosine, warmup 0.03 | the same |
| Epochs | 3 | 3 |
| Batch | 4 per device, 4 accumulation steps: 16 | the same |
| Optimizer | adamw_torch, weight decay 0, max_grad_norm 0.3 | the same |
| Base weights | 4-bit nf4, double quantization, bf16 compute; bf16 training | the same |
| Gradient checkpointing | on, as in SFT | the same |
| Dropout | off | off |
| `max_length` | None | None, no packing |
| Seed | the adapter's, as `seed` and `data_seed` | the same |
| Checkpoint | after the final step | after the final step |
| Logging | the first step, then every 5 | the same |
| Libraries | the training lock's: TRL 1.14.1, PEFT 0.21.2, transformers 5.18.0 | the same |
| GPU | one L4 on Modal | the same |

On the same rows, batch and epochs the two arms take the same optimizer
steps on the same chosen tokens; DPO also sees the rejected answers and
the reference. Every other field is SFT's (protocol, Training rules,
amended 2026-10-06, and `RECIPE` in `training/train_sft.py`).

- Reference: DPO passes the seed's SFT adapter to TRL's `DPOTrainer` as
  a `PeftModel` with no `peft_config`. TRL 1.14.1 then adds an adapter
  named `ref`, a copy of the trained one, and computes the reference log
  probabilities with it, so the reference is the SFT adapter, frozen. The
  first logged step's rewards are therefore 0; a run whose first logged
  chosen or rejected reward exceeds 0.001 in absolute value stops as a
  pipeline defect (Failures). Before saving, the `ref` adapter is
  deleted, so the saved adapter is the trained one alone, and `ref/` is
  left out of every hash and publication.
- Lengths: TRL 1.14.1 defaults `max_length` to 1,024 tokens, drops a pair
  whose prompt alone reaches it and cuts the others there, without an
  error; the longest SFT row is 1,604 tokens ([run
  manifest](../results/sft-v1/sft-v1-s17/run_manifest.json)). Its
  `DPOConfig` has no other length field, no `max_prompt_length` or
  `max_completion_length`. Both arms
  set `max_length` to None, and each run stops, as a pipeline defect
  (Failures), unless the trainer kept every pair or row whole: for DPO,
  no pair dropped and each one's prompt, chosen and rejected tokens those
  the pairing encoded; for the control, SFT's `check_prepared`. A parity
  test checks every pair's prompt tokens against the sampler's render, as
  `training/tests/test_parity.py` checks the SFT rows against the served
  one.
- Dropout: TRL's `disable_dropout`, on by default, zeroes every dropout
  module in DPO, LoRA's included; the control sets LoRA dropout to 0
  itself. SFT trained with 0.05.
- Source: the TRL behaviour these bullets rely on was read in TRL
  1.14.1's `trl/trainer/dpo_trainer.py`, `dpo_config.py` and `utils.py`;
  the CPU smoke (Order, step 5) runs it before any paid run.
- Out of memory: the per-device batch halves, from 4 to 2 to 1, with the
  accumulation doubling, so the effective batch stays 16 and the steps
  stay matched; that is not a change of recipe. A run out of memory at
  batch 1 is a failure. No other library, quantization or model replaces
  the recipe.
- Failures: a run the platform stops from outside, by a preemption or a
  lost container, runs again from scratch, unchanged. A run stopped by
  the reference check or the length check above shows a pipeline defect,
  not a result: a correction named here fixes the defect, and the run
  runs again from scratch with the same recipe, seed and pairs. Any other
  error, an out-of-memory error at batch 1 included, or a NaN or infinite
  value in a logged loss or gradient norm or in the saved adapter's
  weights, makes the run a failure: it is reported as such and is not
  re-tuned or run again with another setting. Nothing else makes a run a
  failure; no run is judged from the shape of its loss or reward curves.
  If any of the six is a failure, the primary reading is reported not
  run.
- Records: each run's manifest (recipe, seed, pairs, steps, libraries,
  device and the pairs' digest), its loss and reward logs, and the
  SHA-256 of each adapter's weights and config are committed, as SFT's
  are. The six runs train on one image.

## Rows and reading

The six rows' prepares, settings, order, in-session gate and image rule
are in the [self-served note](self-served-runs.md), Preference stage
rows. The primary reading, as the protocol registers it: the three-seed
mean of DPO minus control on test C4 strong exact, paired by case over
the 40 ready test cases with the SFT headline's estimator, the mean taken
inside each resample of `draw_indices(40)` and discordant cases counted
on the seed-averaged case differences. It reads as a gain or a loss only
if its interval excludes 0, at least 10 cases are discordant and no
seed's own difference has the sign opposite to the mean's, 0 not counting
as opposite. If the first two hold and a seed's difference is opposite,
it reads "seeds disagree, no conclusion"; otherwise it is inconclusive.

Why the guard: the interval resamples the 40 cases with the adapters
fixed, so it covers case sampling and not the spread between training
seeds. Under the registered rule alone, one pair of SFT seeds trained by
one recipe reads as a gain over the other ([seed-pair
readings](evidence/dpo-power.json)), so a DPO-minus-control mean could
pass that rule on the strength of one seed. The guard asks every seed's
difference not to point against the mean. The plan behind this stage
also asked the net count to exceed a self-served rerun-noise bound, and
there is none: seed 2026's second test pass flipped none of the 40 ready
C4 cases, and the protocol registers that it sets no noise bound
(Training rules, amended 2026-10-20). The guard takes that place.

Each seed's difference is shown, in seed order, with its interval and
discordant count, and enters the reading only through the guard. If an
adapter is not trained, or one of the six test passes is not run, the
primary reading is reported not run, and the rest is shown as
description. Code committed before the six test passes are scored
computes every number of the reading, and CI rebuilds its output with
`--check`.

## Power

`scripts/dpo_power.py` reads the committed outcomes. It first rebuilds
the SFT headline's differences to base, each seed's and the mean's, and
stops unless they equal
[`headline.json`](../results/sft-v1/headline.json); it then writes the
readings between each pair of SFT seeds. Last, with a fixed random seed,
it simulates how often the primary reading reads a gain or a loss at
true effects on a grid, under two assumed noise models calibrated on the
SFT seeds' test outcomes. In the matched model both arms start from the
seed's SFT adapter, and how often an arm keeps that adapter's outcome,
rho, is assumed rather than measured. In the unmatched model the arms
differ like independently trained seeds, by a seed-level shift whose
size, tau, is a point estimate from three seed rates; those rates fit
both no shift and a much larger one, so that model also runs with none
and with a larger one, and as tau grows its false conclusions rise and
its minimum detectable effect grows. The two models therefore do not
bound the reading's error rates. For each, the JSON gives the primary
reading's minimum detectable effect, the smallest effect on the grid it
reads as a gain in at least the share of replicates the JSON names, and
its rates of false conclusions, beside the same figures for the
2026-10-18 rule alone and for a strict guard, shown for comparison.

Its output is [`evidence/dpo-power.json`](evidence/dpo-power.json),
which CI rebuilds with `--check`. The figures are post hoc, since they
rest on test scores that were public when this was written, and none is
copied here or into a page by hand. A null result is published beside
them as measured, with no re-tuning, no further seed and no other recipe.

## GRPO gate

Per seed, over the paired pool's rows: a row's group is its 8 samples of
the first sampling, and each sample's reward is pass or fail as Labels
defines it, status and slots for a needs_clarification row, never
frames.

- Reading: the share of groups with 1 to 7 passing samples, with a
  Wilson score interval at 95 percent. Go only if every seed's lower
  bound exceeds 0.30; No-Go only if every seed's upper bound is below
  0.30; undecided otherwise. The reading is dated when the labels are
  committed.
- Beside it, never read: the share split into format-only variance,
  where every failing sample of the group is malformed, a cut at the
  token cap included, and semantic variance, where some failing sample
  parses; the same share on v1's rows, which the adapters trained on and
  on which the gate is expected, though not bound, to fail; and the
  held-out slice's share.
- GRPO training is not funded. The gate is a published measurement of
  whether GRPO would have a signal on this pool.

## Described, never read

These are shown and never read as a gain or a loss.

- The preference ladder: base, SFT, DPO and control side by side on test
  C4 strong exact, per seed and as three-seed means. Its steps, SFT minus
  base and DPO and control each minus SFT, are paired by case with the
  SFT headline's estimator and shown with their intervals and discordant
  counts; the primary reading, DPO minus control, stands beside them.
  Each step takes two runs of one serving image: the base and SFT rows'
  2026-10-07 runs when the evaluation session reuses the image of
  2026-10-08, else the base and SFT runs on that session's new image
  ([self-served note](self-served-runs.md), Preference stage rows). A
  step without two runs of one image is not shown. On the 2026-10-07 runs
  its first step is the SFT headline's difference, whose reading stands;
  on a new image that step is a second measurement and replaces nothing.
- Per row, its C4 score split by field coverage, as Training rules
  (amended 2026-10-06) asks of every adapter row.
- Guardrails, chosen with this note, per row on its 112 test C4 items:
  the share of answers that parse under the C4 contract; answers cut at
  the 2,048-token cap; over-abstention, of the 80 ready items; false-ready
  of the 32 non-ready items, by gold status; slot match, of the 16
  needs_clarification items; answers holding a think block, expected
  none; and the mean completion tokens per answer.
- The training logs: loss, rewards, reward accuracy and margins per
  logged step, which show whether the recipe moved each adapter.
- Per seed, the histogram of passing samples per group (0 to 8) on v1,
  the paired pool and the held-out slice, with pass@1 and pass@8.
- The verifier v1 count and the audit-probe count (Labels and the
  verifier).
- The memorisation ladder, per seed: greedy strong exact on ready items
  by predicate count, for v1 rows (trained on), for pool rows, the paired
  pool and the held-out slice apart (never seen), and for the ready items
  of the SFT seeds' committed served test C4 passes of 2026-10-07,
  whatever image the evaluation session uses; v1's and the pool's
  needs_clarification rows are shown apart, by status and slots as Labels
  defines them. The first two rungs come from the offline path and are
  labelled on train probes; the test rung is served and labelled on the
  test probes. The test rung cuts by predicate count test outcomes that
  were public when this was written, a cut chosen on 2026-12-10, and is
  labelled post hoc. Every place that shows it says so.
- No preference-stage row is set against a hosted row or a baseline row.

## Records and checks

- Committed: the pool and its manifest; per seed and sampling, the
  samples with their labels, finish reasons and both counts' inputs,
  gzipped without a timestamp as `data/train/v1/sft.jsonl.gz` is, beside
  a manifest that records the digest of the uncompressed lines; the
  self-check answers and the memorisation ladder's answers; the pairs;
  the histograms, the gate and the memorisation ladder's tables; the
  training records.
- CI rebuilds the pairs, the histograms, the gate, the memorisation
  ladder's tables and the two counts from the committed labels with
  `--check`. It labels again with tshark a subsample of the samples drawn
  with `random.Random(17)` and compares its labels byte for byte. The
  subsample's size is fixed in code before the first sampling request,
  from the time a label takes in CI, so that the Python job stays inside
  GitHub's six-hour limit; it changes no label or reading. The pool is
  checked as v1 is: every rule on the committed rows, and a tshark
  rebuild of a prefix.
- Every new module that builds the pool, a prompt, a sample, a label or
  a pair joins its side's gold-isolation contract in `pyproject.toml`.
- Where that code and this note differ, this note holds.

## Order

1. This note, the protocol's Preference stage section, the self-served
   note's Preference stage rows and the power script with its JSON are
   committed and merged before any preference-stage request.
2. The pool builder and the pool, the leak tests, the audit probes, the
   train-probe scorer, the sampling function with its self-check and
   memorisation ladder, and the subsample's size are committed and
   pushed.
3. The owner runs the sampling session (paid).
4. The maintainer labels the samples on CPU in the test image and
   commits the samples, the labels, the histograms, the dated gate, the
   memorisation ladder, the two counts and the pairs. If a seed has fewer
   than 100 pairs, the fallback session runs, and the pairs are made from
   it.
5. The pairing, both trainers with their checks and parity test, a CPU
   smoke and the Modal training app are committed; the owner runs the six
   training runs (paid), and their records are committed.
6. The code that computes the reading is committed; the new dev and test
   prepares are made and seeded, the test one's admission is committed
   on its own and pushed, and the owner runs the evaluation session
   (paid) under the self-served note's rules.
7. The maintainer publishes and scores the runs, and that code writes
   the reading, which CI rebuilds with `--check`.

Every session of the stage runs under the Modal workspace's usage limit,
USD 20 a month on total usage with credits included, which the owner
sets before the first (owner ruling of 2026-12-10).

## Limits

- The stage was designed after every test score was public (When this was
  written). The protocol's rule keeps test answers and outcomes out of
  the pool, the pairs and the recipes; it could not keep the people who
  designed them from knowing the scores. The self-check's parse
  tolerance was set from seed 2026's two served test passes, and its
  byte threshold beside them.
- 40 ready test cases. The interval covers case sampling with the six
  adapters fixed, and the seed guard is a coarse check over three seeds,
  not a model of seed variance. The power figures are post hoc and rest
  on simulated noise: the matched model's rho is assumed and the
  unmatched model's tau is a loose point estimate, so neither model
  bounds the reading's error rates.
- Batched GPU sampling is not bitwise reproducible: the committed samples
  are the record, and a rerun would draw others.
- The pool recombines v1's 38 predicates in v1's handwritten wordings:
  unseen compositions, not unseen fields, operators, values or wordings.
  What the arms learn from it may not reach the handwritten test
  requests.
- Labels come from three train probes. A chosen answer strong exact there
  can still be wrong on other packets; the audit probes count how often,
  and the count changes no pair.
- needs_clarification samples are rewarded on status and slots alone;
  their question is not read.
- Neither v1 nor the pool has a not_expressible row, so neither arm sees
  that status in training (2026-12-27: not in a chosen answer; ten of
  DPO's rejected ones, seven of seed 17's and three of seed 42's, have
  it); the test's not_expressible items are shown apart, as false-ready
  per gold status is.
- The offline path is not the server. The self-check bounds the
  difference on 40 dev items only, and loosely: up to 8 of the 40 may
  differ and up to 4 fewer may parse, so offline samples may fail to
  parse more often than served answers would. The memorisation ladder's
  first two rungs come from that path, labelled on train probes, while
  its test rung is served and labelled on test probes.
- The control matches optimizer steps, effective batch and chosen
  tokens. DPO also sees the rejected answers and a reference model, and
  spends more compute per step; the reading asks whether those add
  anything over more SFT on the same chosen answers, not which arm wins
  at equal compute.
- C4 alone: the new rows' C1 to C3 are not run.
- The gate measures the SFT adapters' samples. It says whether GRPO would
  have a signal on this pool, not what GRPO would do.

## Reworded requests: amendment of 2026-12-23

Amended 2026-12-23, before any preference-stage request (owner rulings
R12 to R15, below). The stage gains a second prompt pool, `pool-v2`, new
wordings of `pool-v1`'s requests, and one secondary reading. Everything
above still holds except where What changes, below, says otherwise.

Ended 2026-12-25, before any sampling request: both pilots failed (Results
and corrections, below). As The pilot registers for that case, `pool-v2` is
not built and the secondary reading is not run. What changes no longer
applies, and everything above this section holds as registered on
2026-12-10, but for two changes to Sampling that Results and corrections
dates to 2026-12-25.

### Why, and what was known

On 2026-12-23, before this section was written, no sample, pair or
preference-stage adapter existed, and `pool-v1`'s rows existed only as
the dry run's; they are built and committed with it. Every test score was
public, as on 2026-12-10, and so were both field sets' readings, scored
the day before.

Set A's result prompted this change. Its requests are worded by the
training grammar, as the pool's are, and the three SFT seeds answer 0.988
of them strong exact ([reading](../results/field-v1/reading.json)). A pair
needs a right and a wrong answer to one prompt. On a pool worded that way
eight samples will rarely hold both, so a seed would probably find fewer
than the 100 pairs it needs, the fallback might not find them either, and
the stage would then end at SFT. That is a judgement, not a measurement:
nothing had been sampled. The change is post hoc to set A, and no
preference-stage adapter is read on that set.

What it does about that rests on three things that are not test results:

- Dev. In 3 of the 12 ready dev cases all three SFT seeds answer one
  wording strong exact on C4 and miss the other, with every gold field
  retrieved for both (`mei-0001` and `mei-0002`, `mei-0003` and
  `mei-0004`, `mei-0009` and `mei-0010`, runs of 2026-10-07).
- The training text. v1 and `pool-v1` share eight sentence frames and two
  wordings of each predicate, and 1,344 of the pool's 1,349 rows before
  the cap share an 8-word run with a v1 request
  ([`dry-run.json`](evidence/pool-v1/dry-run.json)).
- The first plan. Since 2026-09-15, before any test request, the protocol
  has said that a hosted model would paraphrase the training requests. v1
  never got that (protocol, Training rules, corrected 2026-10-18).

R5 turned a paraphrased pool down on 2026-12-10 for the work it needs,
when the dev scores and the shared wording were already known, and left
it to "be registered on its own". This section registers it.

No test answer or score chose any part of this section. The test scores
were known, and on 2026-12-23 the maintainer also counted how often the
three seeds give one and the same C4 answer to a ready item: 248 of 256
times on set A, 5 of 24 on dev and 16 of 80 on test. The test count
points the way this change goes. It is reported because it was counted;
nothing here rests on it.

### Rulings

The owner ruled R12 to R15 on 2026-12-23, each as recommended but for one
number: three rewordings a row, in the pilots and in the full run alike,
where the recommendation had two.

- R12, the change: `pool-v1` stays whole and `pool-v2` is added beside
  it. Rejected: the stage as registered on 2026-12-10, likely to end for
  want of pairs; the new wordings in place of `pool-v1`, which would lose
  the registered pool, its gate and a comparison of two wordings of one
  composition; new phrases for the grammar's predicates, which would
  change its phrases and keep its sentences; and a pilot sampling of
  `pool-v1`, which the first session measures better.
- R13, the disclosure: this section says that set A's result prompted it.
- R14, hosted models write and check the rewordings, for at most USD 4 in
  all, after a pilot on rows outside the pool. If the pilot fails, the
  stage runs as registered on 2026-12-10.
- R15, the secondary reading. The handwritten test stays primary.

### Teacher and checker

| | Teacher | Checker |
| --- | --- | --- |
| Model | `deepseek/deepseek-v4-pro-0813` | `z-ai/glm-5.2` |
| Route, through OpenRouter, no fallback | `deepinfra` (fp8) | `alibaba/fp8` |
| Config, the dev bake-off's unchanged | [config](evidence/bakeoff/configs/deepseek-v4-pro-0813_deepinfra_enabled-false.json) | [config](evidence/bakeoff/configs/glm-5.2_alibaba-fp8_enabled-false.json) |
| Settings | temperature 0, seed 17, thinking off, JSON mode, at most 2,048 output tokens | the same |
| USD per million tokens, in and out | 1.30 and 2.60 | 0.966 and 3.036 |
| Sees | a row's request and three styles | one rewording |
| Writes | three rewordings, one per style | a display filter, or a status and its open slots |

- The teacher writes requests and nothing else. It never sees the filter,
  the IR, the frames, the row's status or a dev or test text, and no
  target or label comes from it: a target is still the grammar's, and a
  label still the frames pinned tshark selects.
- Its system prompt is `TEACHER_PROMPT` and its five styles are `STYLES`
  in [`reword.py`](../../src/dfilterforge/reword.py), as committed with
  this section. The styles are general: a ticket title, a spoken
  question, a sentence with its conditions in another order, engineers'
  shorthand and everyday words. Whoever wrote them could read every dev
  and test request and every seed's answers, all public here, and knew
  which dev requests the seeds miss. Neither text quotes or rewrites a dev
  or test request.
- A row's three styles are drawn without repeats by one
  `random.Random(17)` that goes through the rows in file order.
- The checker answers the C1 prompt that scoring uses, its latest
  version, with the two user assumptions and no field list. With this
  config it has the best C1 score of the bake-off's dev passes: 20 of 24
  ready items strong exact, and exactly the gold slot on all 8
  needs_clarification items
  ([scores](../results/dev-glm-5.2-2026-09-26/scored/summary.json)). Those
  eight leave an address, a port, a value or a direction open; none leaves
  a field or a protocol open, as 51 of the pool's 173 such rows do.
- The teacher won the bake-off's frontier slot on dev. It is also the
  hosted row with the best test C4 score, which was public. Both models'
  weights are MIT-licensed
  ([teacher](https://huggingface.co/deepseek-ai/DeepSeek-V4-Pro-0813),
  [checker](https://huggingface.co/zai-org/GLM-5.2)), and OpenRouter lists
  the teacher among the models whose output may be used for distillation
  ([list](https://openrouter.ai/collections/distillable-models)), all read
  on 2026-12-23. The checker's answers train nothing; they only drop
  rewordings.

### What is kept

A rewording is dropped by the first of these rules it breaks:

1. `no_rewording`: the teacher gave no reply in three attempts, or one
   that is not a JSON object whose `rewrites` is a list of three strings.
2. `form`: with outer spaces trimmed, it is not one line of 1 to 400
   printable ASCII characters, or it holds no word, or more than the 64
   that field retrieval accepts.
3. `duplicate`: but for case and spacing, it repeats a request of v1 or
   `pool-v1`, its own row's request or an earlier rewording.
4. `filter_syntax`: it holds `==`, `!=`, `&&` or `||`, or a field name: a
   word that starts with `ip.`, `tcp.`, `udp.`, `dns.`, `mdns.`, `eth.`
   or `frame.` and goes on with a letter.
5. `dev_test_text`: it shares an 8-word run with a dev or test request
   or, for a needs_clarification row, a 4-word run with a dev or test
   non-ready request that is not all numbers and protocol names. v1 was
   held to both, to the second in its open-slot phrases alone; here it
   covers the whole rewording.
6. `template_text`: more than half of its 3-word runs occur in the
   requests of v1, `pool-v1` and its own row. All 40 dev requests would
   pass; the highest share among them is 0.40.
7. `no_check`: the checker gave no reply in three attempts, or one that
   does not parse.
8. `check_status`: the checker's status is not the row's or, for a
   needs_clarification row, its open slots are not exactly the row's one.
9. `check_frames`: for a ready row, tshark refuses the checker's filter, or
   the filter breaks a shortcut rule against the rewording or selects other
   frames than the row's on any of the three train probes. The checker's
   dev answers use two field names that tshark 4.6.8 does not have, so in
   its filters `tcp.flags.ecn` is read as `tcp.flags.ece`, and a
   comparison on `mdns.<name>` as the same comparison on `dns.<name>` in
   an mDNS packet.

The checker is asked about every rewording that passes the first two
rules; the others need no model and are applied afterwards. A kept
rewording takes its row's target, frames and side of the 70/30 split, so
a composition never has a wording on each side. needs_clarification
rewordings are then capped at floor(ready x 211 / 1,088), with ready
`pool-v2`'s own ready rows, drawn by `random.Random(17).sample` in file
order, as `pool-v1`'s are.

### The pilot

The builder also labels candidates 8,400 to 10,399 under the pool's
rules, which keep 236 ready and 115 needs_clarification rows there. One
`random.Random(17)` draws 50 of the first and then 10 of the second, from
each list in candidate order. The first 25 and the first 5 drawn are
pilot 1; the rest are pilot 2. No pilot row or rewording enters a pool, a
sample, a pair or a reading.

The teacher rewords pilot 1's 30 requests. The checker answers the
rewordings, and also the 30 requests as the grammar wrote them. The pilot
passes if both of these hold:

- At least 45 of the 90 rewordings are kept. At that rate the full run
  adds about 1,100 rows to the paired side. If `pool-v1` gave no pair, a
  seed would need about 1 in 10 of them to draw both a right and a wrong
  answer; no pilot measures that share, the first sampling does.
- At most 1 in 20 of the kept rewordings is wrong. All of them are read
  against their rows' filters. A rewording is wrong when its plain
  reading asks for other packets than the filter selects or, for a
  needs_clarification row, when it fills the open slot or opens another.
  A DNS reply repeats its question, so a rewording that asks for a record
  type, or for a question of that type, takes queries and replies alike,
  as the row's own request and the dev golds do. One that says queries,
  lookups or replies where the row's filter does not is narrower, and so
  wrong. One with two fair readings, the row's among them, is counted
  apart as ambiguous and decides nothing.

If pilot 1 fails, one correction may change the teacher's system prompt or
its styles, or add to rule 9 a field name the checker uses and tshark 4.6.8
does not have, and nothing else. It is added as a second version beside the
first, dated here and pushed before pilot 2 is sent, and pilot 2 must pass
the same two conditions on its own rows. If pilot 2 fails too, `pool-v2` is
not built, and the stage runs as registered on 2026-12-10 without the
secondary reading.

The checker's score on the 30 requests the grammar wrote tells its mistakes
from the teacher's and decides nothing. No adapter answers a pilot row.

### The full run

After a pilot passes, the same prompt, styles, models and settings go to
all 1,070 rows of `pool-v1`: 1,070 requests to the teacher and at most
3,210 to the checker. They go once, and no row is asked again for a better
rewording.

- Every kept rewording is used. There is no target count, and none is
  dropped for being easy or hard for an adapter.
- 50 rows of `pool-v2`, drawn by `random.Random(17).sample` in file order,
  are read as the pilot's are, and the wrong and ambiguous ones are
  counted and published with their texts. If more than 5 are wrong,
  `pool-v2` is not used, and the stage runs as registered on 2026-12-10
  without the secondary reading. The limit is coarse: 5 wrong of 50 fits a
  true rate from 3 to 22 percent. Otherwise the wrong ones stay in, since
  the rows nobody read are as likely to be wrong.

### How a run is sent

- The teacher's requests go first and then the checker's, up to four at a
  time.
- A request that ends in a timeout, a transport error or an HTTP error is
  sent again, three attempts in all. Any other reply is final. Eight such
  failures in a row end the call.
- Four HTTP errors are no attempt, because they say nothing about the
  request. A rate limit, 429, is waited out. A refusal of the key, the
  credit or the route, 401, 402 or 404, stops the run until its cause is
  fixed. A request that a content filter refuses every time therefore
  costs only itself: it is dropped as `no_rewording` or `no_check`.
- The caps are USD 0.30 for each pilot and USD 3.40 for the full run, 4.00
  in all. The runner sends no request that could take a run past its cap.
- A run that an outage, an interruption or a refusal stopped is resumed.
  One that reaches its cap ends there, and what it leaves unanswered is
  dropped as `no_rewording` or `no_check`.
- If a model's first reply shows thinking, or a route or a model is gone,
  the run ends and nothing it received is used. A route that answers
  nothing but HTTP 429 for 24 hours counts as gone. A dated correction here
  names the replacement, the pilot it must pass and the caps that are left,
  since what the ended run was charged counts toward the USD 4, before
  anything else is sent.

### What changes

- Sampling: the first session samples the rows of v1 and of both pools,
  with the settings and self-check above. A fallback samples both pools
  again too.
- Labels: a `pool-v2` row's samples are labelled as its source row's are,
  with the shortcut rules read against the rewording.
- Pairs: they come from the paired side of both pools, still at most one
  per seed and row, and both pools count toward the 100 a seed needs. A
  composition can give a seed up to four pairs. The counts are shown per
  pool.
- Training: both recipes stand. R9's "about 20 to 140 steps" counted
  pairs from `pool-v1` alone; more pairs mean more steps, the same number
  in both arms.
- GRPO gate: it still reads the paired side of `pool-v1` alone, in the
  first sampling, so this change alters neither its rows nor its rule.
  `pool-v2`'s share of mixed groups stands beside it and decides nothing.
- Described: the histograms, pass@1, pass@8, the verifier v1 count and the
  audit-probe count are shown per pool. The memorisation ladder gains
  `pool-v2`'s rows as a rung, and for every ready composition with a kept
  rewording it sets the grammar's request beside the mean of its
  rewordings, per seed. The share of each pool's ready rows whose prompt
  lists every gold field is shown, with pass@1 and pass@8 for the rows on
  each side of it.
- Held-out side: in both pools it still enters no pair, training run or
  gate.
- "Everything else describes" (protocol, Preference stage) now has one
  exception, the secondary reading below.

`pool-v1`'s rows and counts, the sampling settings, the verifier, the pair
rule, the 100-pair floor, both recipes, the six served rows, the primary
reading, its seed guard and the gate's rule do not change.

### Secondary reading

Does preference training help on requests worded as `pool-v2`'s are, in
compositions no adapter trained on? The reading is DPO minus control on
the ready rows of `pool-v2`'s held-out side.

- Answers: after the evaluation session, the sampling function loads nine
  adapters in turn, SFT, DPO and control for each seed, and decodes every
  held-out prompt of both pools once, greedily, in one session on one
  image. Before each adapter it runs the self-check under Sampling
  against that adapter's own served dev C4 answers, the runs of
  2026-10-07 for the SFT adapters. A failed check waits, as there, for a
  correction named here that fixes a defect. If none is found, the
  secondary reading alone is reported not run; the adapters and the
  primary reading stand.
- Score: strong exact on the three train probes, the verifier that labels
  the pairs. A composition's score is the mean over its kept rewordings.
- Reading: the three-seed mean of DPO minus control, paired by
  composition, with the primary's estimator over the n held-out
  compositions that have a kept rewording (`draw_indices(n)`), and with
  the primary's rule: a gain or a loss only if the interval excludes 0,
  at least 10 compositions are discordant and no seed's own difference
  has the sign opposite to the mean's; "seeds disagree, no conclusion" if
  only the last fails; otherwise inconclusive.
- It is run whatever the primary reads, and the code that computes it is
  committed before the six test passes are scored. If an adapter is not
  trained it is reported not run.
- It never stands in for the primary, which asks about handwritten
  requests. This one asks about requests by the model that worded
  `pool-v2`'s training prompts, on the probes that labelled the pairs. A
  gain here beside an inconclusive primary is reported as exactly that.
- The needs_clarification rows, the held-out requests the grammar wrote
  and the SFT adapters' answers are shown and never read.

### Order and records of the change

1. This section, `pool-v1` and both pilots' rows, the teacher's prompt,
   the runner and the code that applies the rules are committed and
   pushed before the first request to either model. A push is enough; the
   merge may follow.
2. The owner runs pilot 1 (paid). The maintainer applies the rules, reads
   what is kept, and commits the replies, each rewording's outcome, the
   readings and a dated line below before anything else is sent. Pilot 2,
   if needed, goes the same way.
3. The owner runs the full run (paid). The maintainer builds `pool-v2`,
   reads its 50 rows and commits both with a dated line below, all pushed
   before the first sampling request.
4. Order, above, goes on from its step 2. The secondary reading's answers
   follow the evaluation session of step 6.

`docs/results/reword/` holds a directory per run: every attempt, the
settings, prices, endpoint hosts and charges, each rewording's outcome,
the counts kept and dropped by rule, style, status, predicate count and
field, and the reading, which says whether a person or an AI agent made it.
`data/train/pool-v2/` holds the rows and a manifest that counts them. CI
rebuilds the outcomes, the counts and `pool-v2` from the committed replies
with `--check`, and the leak tests extend to `pool-v2`. The nine adapters'
answers to the held-out prompts are committed with their labels, gzipped as
the samples are, and CI rebuilds the secondary reading from them with
`--check`. If the platform stops their session, it runs again from scratch
and its partial output is never read.

### Limits of the change

- One model writes every rewording, in five styles. They are not how
  users write, and the test's handwritten requests stay the only ones
  that are.
- The checker drops what it cannot answer, right or wrong, so `pool-v2`
  leans toward requests a strong model finds easy. The counts by predicate
  count show how far, and the two-wording comparison holds only for the
  requests that were kept.
- A kept rewording can still be wrong where the checker errs the same way
  or three probes cannot tell two meanings apart. The 50 readings estimate
  how often, and they are one reader's judgement.
- A kept rewording that is ambiguous, or that the checker misread as its
  row's, is labelled by the row's reading. An adapter that takes its other
  reading is labelled wrong, and that answer can be a pair's rejected one.
  The 50 readings count both; only the wrong ones have a limit.
- The audit probes come from the train probes' recipes and witnesses, so
  they accept what the train probes accept. A low audit count is not
  evidence that a label, a kept rewording or the secondary score is right.
- The secondary reading has no error-rate figures of its own. Its interval
  resamples compositions with the adapters fixed, so training noise is
  outside it, and the compositions share 38 predicates, so they are not
  independent. With more units than the primary's 40 cases the interval is
  narrower while the training noise stays, so a false gain or loss may be
  more frequent than the primary's.
- More wordings in training may lift DPO and the control alike. Only
  their difference isolates the preference signal.
- `pool-v2` holds at most `pool-v1`'s 38 predicates on 22 fields. It adds
  wordings, not fields, operators or values.

### Results and corrections

- 2026-12-25, pilot 1, sent with `reword-v1`: failed on both conditions.
  Of its 90 rewordings 32 were kept, where 45 are needed, and 3 of the 32
  are wrong, where at most 1 may be. The reader, an AI agent, found 27
  right and 2 ambiguous. The text rules dropped 24: 15 as
  `template_text`, and 9 as `filter_syntax`, all in the engineers' style.
  The checker's rules dropped 34: 24 as `check_frames`, 9 as
  `check_status` and 1 as `no_check`. The checker answered 22 of the 30
  requests the grammar wrote as their rows. The run sent 150 requests,
  none of which failed, for USD 0.11
  ([counts](../results/reword/pilot-1/summary.json),
  [reading](../results/reword/pilot-1/reading.json)).
- 2026-12-25, the one correction, before any request of pilot 2:
  `reword-v2`, beside `reword-v1` in
  [`reword.py`](../../src/dfilterforge/reword.py).
  - Prompt, `TEACHER_PROMPT_V2`, on what a request asks for: pilot 1's
    wrong rewordings, kept and dropped alike, mostly call a DNS question a
    query or change what a "not" leaves out. All six rewordings of "have
    the DNS response flag clear" said "not a DNS response" in some form,
    which takes packets that are not DNS too. So the new prompt sets a
    right wording beside each usual mistake. It quotes the grammar's
    phrases, and, the DNS response flag aside, the values in them are in
    no row.
  - The same prompt, on wording: a rewording repeats no three words in a
    row from the request, names and numbers apart, and does not open with
    "Show packets that", "Which packets" or "Packets that", because
    `template_text` counts three-word runs.
  - The same prompt, for the checker's sake: in 13 of the 24
    `check_frames` drops the checker had written `ip.dst in 10.0.0.0/8`,
    which tshark refuses, or a bare flag such as `!tcp.flags.ack`, which
    tshark reads as "has no such field". The first came mostly after the
    short form 10/8. The second came in 5 of the 6 rewordings that said
    TCP "without" a flag, against 3 of the 13 that said it was off or not
    set. So the teacher now writes a network in full and says that a flag
    is off, and `pool-v2` leans that much further toward requests the
    checker can answer.
  - Styles, `STYLES_V2`: the same five names, so each row draws the same
    three, in more exact words. The engineers' one now asks for words, not
    symbols.
  - Rule 9: `dns.rcode` in the checker's filters is read as
    `dns.flags.rcode`. The checker wrote it once in pilot 1, in a
    rewording that `filter_syntax` drops.

  Whoever wrote it had read pilot 1's rewordings and the checker's
  answers. Both pilots' requests were read while `reword-v1` was being
  written. Pilot 2's were not read again, but a script listed the
  four-word runs each draft shares with them. Drafts were tried on two
  other models in the teacher's place, with pilot 1's requests and 90 of
  the grammar's that are in no pool or pilot, and AI agents judged the
  results. That chose the wording; it measures neither hosted model, and
  nothing those models wrote is kept. The two hosted models, their
  settings, the checker's prompt, the other rules, the caps and both
  conditions stay, and pilot 2 must pass on its own rows.
- 2026-12-25, pilot 2, sent with `reword-v2`: failed on both conditions.
  Of its 90 rewordings 43 were kept, where 45 are needed, and 3 of the 43
  are wrong, where at most 2 may be. The reader, an AI agent, found 39
  right and 1 ambiguous, and two more, not told which rewordings were
  kept, gave the same verdict on every one. The 3 wrong ones exclude "a DNS
  query for AAAA records" or "DNS requests for AAAA" where the filter
  excludes every packet with that question, replies too. The text rules
  dropped 19: 12 as `template_text` and 7 as `dev_test_text`. The checker's
  rules dropped 28: 20 as `check_frames` and 8 as `check_status`. The
  checker answered 26 of the 30 requests the grammar wrote as their rows.
  The run sent 150 requests, none of which failed, for USD 0.10
  ([counts](../results/reword/pilot-2/summary.json),
  [reading](../results/reword/pilot-2/reading.json)).

  Rule 5 does not say what a word is. The code takes every run of letters
  or digits, as v1's check does, so an address is four words or more. Two
  of the 7 `dev_test_text` drops, pilot-0057-1 and pilot-0057-3, share only
  the end of an address and the "and" after it with a dev request. With an
  address counted as one word both would be kept, 45 in all, and the first
  condition would hold; the 3 wrong ones would still fail the second.
- 2026-12-25, what follows: the one correction is used, so the rewording
  ends here. The full run is not sent, and the USD 3.79 of the USD 4 that
  the pilots left is not spent. The stage goes on from step 2 of Order with
  `pool-v1` alone. Its first sampling may still leave a seed short of 100
  pairs, as Why, and what was known expected; the registered fallback is
  then the only second try.
- 2026-12-25, the code of Order's step 2, before any sampling request. It
  makes two changes to Sampling:
  - Fallback: the second sampling answers the paired pool's 749 prompts
    alone, not all 2,369. The gate, the histograms and the memorisation
    ladder keep reading the first sampling, so nothing would read the other
    answers, which would triple the session's cost. Its v1 count is
    therefore over the paired pool's ready samples.
  - Self-check: it also fails if the engine reads another number of tokens
    in a dev prompt than the server did, which means a prompt rendered
    otherwise.

  It also settles what the sections above leave open:
  - The sampler refuses an adapter whose two files do not have their
    published digests ([list](../results/sft-v1/adapters.sha256)).
  - The pair's prompt: every sample's line records the SHA-256 of the token
    ids the engine read, and the pair carries it, so that training can show
    it renders the same prompt.
  - The engine's fingerprint is recorded beside the server's. A difference
    stops nothing; the self-check decides.
  - Modal starts a preempted function again by itself, in the same session.
    The seed then runs again from scratch, as Session has it for a later
    one.
  - The audit probes are a second list in `scripts/train_data.py`. The
    builders of v1 and the pool read the first one, as before.
  - Verifier v1 cannot judge a sample of a row that selects no packet before
    the witness tail, as 38 of the 1,985 ready rows do. The silent-wrong
    samples of those rows are counted beside its count.
  - A filter that meets a time or output bound runs once more, alone, before
    the answer is charged with it, because eight run side by side.
  - CI labels 400 samples of each seed again. A label takes 0.16 s in the
    test image on two CPUs, so that adds about three minutes a sampling. It
    also runs the audit probes again on every pair's chosen answer.
- 2026-12-26, the first sampling: no seed has 100 pairs, so the fallback
  runs, and the GRPO gate reads No-Go
  ([readings](../results/preference/sampling-1/readings.json)). But for the
  test rung, every answer below comes from the offline path, beside the
  server, and is labelled as Labels and the verifier registers.
  - Session, 2026-12-25: seed 17 alone, then seeds 42 and 2026 one after the
    other, each in an app of its own. Each passed its self-check: 37, 38 and
    38 of its 40 answers equal the served ones, the same number parse on both
    sides (37, 35 and 36), and every dev prompt has the served length. A seed
    took 28 to 30 minutes, and Modal billed USD 1.19 for the three
    ([Measured](self-served-runs.md#measured)).
  - Labels and pairs, 2026-12-26. The pass rates and the last three rows are
    the paired pool's, 749 rows:

    | | Seed 17 | Seed 42 | Seed 2026 |
    | --- | ---: | ---: | ---: |
    | Pairs, where each seed needs 100 | 64 | 44 | 63 |
    | on ready rows / on needs_clarification rows | 51 / 13 | 27 / 17 | 40 / 23 |
    | Rejected answer: silent-wrong | 28 | 14 | 21 |
    | invalid | 21 | 11 | 13 |
    | malformed | 3 | 6 | 19 |
    | abstained, a wrong slot included | 9 | 5 | 6 |
    | false-ready | 3 | 8 | 4 |
    | pass@1 / pass@8 | 0.974 / 0.997 | 0.980 / 0.996 | 0.970 / 0.996 |
    | Rows on which all 8 answers pass | 683 | 700 | 682 |
    | Rows with 1 to 7 passing | 64 | 46 | 64 |
    | their share, the gate's reading [95% Wilson] | 0.085 [0.067, 0.108] | 0.061 [0.046, 0.081] | 0.085 [0.067, 0.108] |

    The pairs are few because the seeds rarely fail on this pool, as
    [Why, and what was known](#why-and-what-was-known) expected. Three mixed
    rows, 2 of seed 42 and 1 of seed 2026, give no pair: their one failing
    answer was cut at the token cap, and a cut answer is never rejected.
  - GRPO gate, read on 2026-12-26: No-Go. Every seed's upper bound is below
    0.30. In 2, 8 and 17 of the mixed groups every failing answer is
    malformed, which is format-only variance. Beside it, and deciding
    nothing, the share is 0.082, 0.049 and 0.065 on v1's rows and 0.047,
    0.078 and 0.084 on the held-out slice.
  - Memorisation ladder, greedy strong exact on ready rows: 1,074, 1,081 and
    1,086 of v1's 1,088, which the seeds trained on; 628, 630 and 634 of the
    paired pool's 636 and 255, 257 and 258 of the held-out slice's 261, which
    they never saw. The test rung is the served test C4 passes of 2026-10-07,
    scored on the test probes: 27, 30 and 38 of 80. Its cut by predicate
    count is post hoc.
  - The two counts: of each seed's 15,880 ready samples v2 rejects 372, 207
    and 208. Verifier v1 accepts 12, 7 and 12 of those and cannot judge 5, 0
    and 2 more. The audit probes reject none of the 51, 27 and 40 chosen
    answers of the ready pairs. They share the train probes' recipes and
    witnesses, so that is no evidence that those answers are right on other
    packets.
  - Pairs that follow the rule and are still wrong: an AI agent read all 171
    and found three. On `pool-0849`, seeds 17 and 2026 both chose an answer
    that takes TEST-NET-1 for 192.0.0.0/24 and, where the request says
    endpoint, tests only the destination. A packet with both ends in
    192.0.2.0/24 would show it, and none of the 337 in the six probes has
    that. On `pool-0688`, seed 42's rejected answer, a false-ready one, is
    right: whichever direction its request means, the same packets match. No
    label, pair or rule changes for this.
  - What follows: the fallback, once, as Sampling registers it and with the
    changes of 2026-12-25. Its pairs replace these for every seed, and no
    adapter trains on these. If a seed then still has fewer than 100, no
    preference adapter is trained and the stage ends at SFT. Nothing else
    changes because of these numbers.
- 2026-12-26, the fallback: 173, 138 and 180 pairs for seeds 17, 42 and
  2026. Each has the 100 it needs, so the training goes ahead, on these pairs
  ([readings](../results/preference/sampling-2/readings.json)). Every answer
  below comes from the offline path, beside the server, and is labelled as
  Labels and the verifier registers.
  - Session, 2026-12-26, started after the entry above was pushed: seeds 17,
    42 and 2026 one after the other, each in an app of its own. Each passed its
    self-check: 37, 38 and 35 of its 40 answers equal the served ones, the same
    number parse on both sides (37, 35 and 36), and every dev prompt has the
    served length. A seed took about 16 minutes, and Modal billed USD 0.65 for
    the three ([Measured](self-served-runs.md#measured)).
  - Labels and pairs, 2026-12-26, from 16 answers at temperature 1.0 to each
    of the 749 paired prompts:

    | | Seed 17 | Seed 42 | Seed 2026 |
    | --- | ---: | ---: | ---: |
    | Pairs, where each seed needs 100 | 173 | 138 | 180 |
    | on ready rows / on needs_clarification rows | 148 / 25 | 100 / 38 | 143 / 37 |
    | Rejected answer: silent-wrong | 92 | 42 | 72 |
    | invalid | 45 | 34 | 37 |
    | malformed | 21 | 31 | 56 |
    | abstained, a wrong slot included | 12 | 15 | 11 |
    | false-ready | 3 | 16 | 4 |
    | Share of the 11,984 answers that pass | 0.963 | 0.970 | 0.961 |
    | Rows on which all 16 pass / none passes | 575 / 0 | 607 / 2 | 566 / 2 |
    | Rows with 1 to 15 passing | 174 | 140 | 181 |

    The last three rows are counted from the labels. The readings leave them
    out, because the gate and the histograms read the first sampling alone.
    Four mixed rows, 1 of seed 17, 2 of seed 42 and 1 of seed 2026, give no
    pair, again because their one failing answer was cut at the token cap.
  - The seeds make different mistakes. In 48 of seed 17's 92 silent-wrong
    rejections, 4 of seed 42's 42 and 10 of seed 2026's 72, one thing alone is
    wrong: the filter tests that a flag's field exists, which holds for every
    packet of the protocol, where the request gives the flag's value. That is
    `tcp.flags.syn` where `tcp.flags.syn == true` is meant. In 2, 7 and 21 the
    tests are the right ones, under a wrong `and`, `or` or `not`. This was
    counted after the fact and decides nothing.
  - The two counts: of each seed's 10,176 ready samples v2 rejects 370, 211
    and 260. Verifier v1 accepts 25, 6 and 5 of those and cannot judge 2, 1
    and 8 more. The audit probes reject none of the 148, 100 and 143 chosen
    answers of the ready pairs, which again is no evidence that those answers
    are right on other packets.
  - Pairs that follow the rule and are still wrong: 4 of the 491. Seeds 17 and
    2026 chose the answer to `pool-0849` described above again. On `pool-0701`
    seed 42 chose an answer that tests for a DNS query where the request says
    unicast DNS. A DNS response over TCP from 192.0.2.0/24 would show it, and
    the six probes hold none. On `pool-0688` seed 42's rejected answer is
    right, again. To find them, every chosen answer's filter was compared with
    its row's on 24,000 made-up packets, and AI agents read the 267 pairs whose
    rejected answer is silent-wrong, abstained or false-ready, 177 of them
    twice.
  - What a needs_clarification label does not see. It reads the status and the
    slot, never the question. In 22 of the 100 pairs on such rows, 0, 4 and 18
    by seed, the two answers are the same but for the slot. In 20 of those the
    rejected answer writes it in a form the contract refuses, such as
    `udp.dstport` for `port`, and is malformed for it; the 2 on `pool-0527`
    name another slot. On `pool-0636` seed 2026's chosen question is about a
    port that the request never mentions. The label also takes the open detail
    to matter. A check on made-up packets, after the pairs were made, found 11
    of the paired pool's 113 such rows, `pool-0688` among them, where no value
    of it changes which packets match, tunnelled packets aside; 11 of the 100
    pairs are on those. No label, pair or rule changes for this or for the four
    pairs above.
  - What follows: both arms train on these pairs, each seed on its own, by the
    recipe and the checks under Training, once their code is committed (Order,
    step 5). Nothing trains on the first sampling's pairs. No setting changes
    because of these numbers.
- 2026-12-26, the code of Order's step 5, before any training run. It
  changes no setting under Training. It settles what that section leaves
  open:
  - What is a run. A command that refuses to start is none, and writes
    nothing: without CUDA, with a start adapter whose two files do not have
    their published digests ([list](../results/sft-v1/adapters.sha256)),
    with a prompt set that does not have its manifest's digest, or with a
    pair of a prompt outside the paired pool. Once a run has started, a
    stop is one of the three under Failures and nothing else: the two
    checks are pipeline defects, every other error is a failure, and a run
    cut off from outside leaves no record and starts again from scratch. A
    process that dies of a fault of its own (SIGSEGV, SIGABRT, SIGBUS,
    SIGFPE or SIGILL) is an error, so a failure. A kill from outside and
    the kernel's kill of a process that used up its host's memory look the
    same, and both count as cut off. A stopped run's directory holds the
    reason and the log so far, and no run starts there until someone
    removes it.
  - The length check also holds each pair's prompt to the digest the
    sampler recorded, in the run as in the parity test: a prompt that
    renders to other tokens stops the run as a pipeline defect.
  - The reference check needs the two rewards in the first log. A first
    log without them stops the run as a pipeline defect, so the check
    cannot pass by finding nothing.
  - A loss that is not finite: transformers leaves one out of the mean it
    logs unless `logging_nan_inf_filter` is off, so the registered stop
    would not see it. Both arms turn the filter off. No update changes.
  - Out of memory is PyTorch's `OutOfMemoryError`, or a `RuntimeError` in
    which cuBLAS, cuDNN or the driver reports a failed allocation. Each
    batch is tried in a process of its own, so that an attempt starts on
    an empty GPU, and every attempt's error is kept in the run manifest.
  - Halving: at 4, 2 and 1 pairs per device an optimizer step holds the
    same pairs, in both arms; a test holds the order. DPO averages the
    micro-batches' mean losses within a step. Where an epoch's last
    micro-batch is short, its pairs therefore weigh more than the others
    in that one step, and by how much depends on the batch. That is so for
    seed 17's 173 pairs at 4 and at 2 pairs per device, and for seed 42's
    138 at 4. The control's loss is the mean over all of a step's chosen
    tokens, the same at every batch.
  - Dropout: both arms zero the dropout modules and leave the adapter's
    config as it is, so each saved `adapter_config.json` keeps SFT's
    `lora_dropout` of 0.05. The field plays no part when the adapter is
    served; the run manifest's recipe has the 0.0 that was trained with.
  - Records: a run manifest also has the digests of the scripts that ran
    and Modal's image id, by which the six runs can be held to one image.
    The runs are written to `dpo-v1-s<seed>` and `ctl-v1-s<seed>` on the
    adapters volume.
  - What ran before any paid run: the parity test, both smokes and a test
    of every stop, in the training image, as SFT's parity test does. CI
    builds no training image; it checks the pairs' reader and the Modal
    app. The smoke runs TRL's trainers on CPU, in 32-bit floats, on a
    model that is not quantized, so it runs what Source names and not the
    GPU's arithmetic. On CUDA TRL computes the tokens' log-probabilities
    with a kernel compiled when the run starts. SFT's three runs ran its
    forward half, for the entropy they logged; DPO's loss, with the
    kernel's gradient, runs first in the rehearsal below.
  - A rehearsal before the six runs, added on the owner's word the same
    day, to run on the GPU what the CPU smoke cannot. Each arm's script
    takes two optimizer steps on seed 17's pairs, on the runs' image and
    GPU, with their recipe, checks and record, and writes under
    `rehearsal/` on the adapters volume, where no run writes. The schedule
    gives the two steps the rates seed 17's run gives its first two, 0 and
    then the peak, so one update is made. It is none of the six runs: its
    adapter is not served or scored, no row, reading or setting depends on
    it, and its manifest says that it is a rehearsal. What it showed is
    reported here. An error or a stop in a rehearsal is no run's failure.
    A defect of the code or of the platform is fixed under a correction
    named here, and the rehearsal is made again. If it shows that the
    recipe cannot run as registered, no run starts until an amendment here
    says what changes and why. Failures holds for the six runs unchanged.
  - 2026-12-27, what the rehearsal showed: both arms wrote a manifest and
    no stop record, on image `im-dHDSp8A0CDBmQSL4czBARe`, and saved their
    adapter in bf16. DPO trained at 4 pairs per device, with no
    out-of-memory note in two steps that hold 32 of seed 17's 173 pairs,
    and those steps took 73.2 seconds; the control's took 26.2.
  - A limit known before the runs. On a 4-bit model TRL keeps the trained
    adapter in bf16, in both arms as in SFT's runs, so a step smaller than
    half the distance between neighbouring bf16 values leaves a weight as
    it is. That half distance is 6.1e-5 for a weight of 0.0156 to 0.0312
    in absolute value, and an AdamW step is about the learning rate at
    most: 5e-5 at DPO's peak, 2e-4 at the control's. In each seed's start
    adapter 20 percent of the A matrices' entries are that large, 9.6
    percent of the adapter, and no entry is larger. So DPO cannot move
    them, and the control can move every entry. No setting changes for
    this. The entries each run left unchanged are counted from its saved
    adapter and reported with its records.
- 2026-12-27, when a run is finished, on the owner's ruling, before any of
  the six runs. It changes no setting under Training. A run is finished
  once its manifest is written: by then its adapter and its log are saved,
  the saved weights are checked and the adapter's two files are digested.
  What the run's process does after that is no part of the run. The entry
  of 2026-12-26 calls a process that dies of a fault of its own a failure,
  and that holds for one that dies before its manifest is written. One
  that dies after it leaves a stop record beside the manifest, written by
  the process that started it: the run is finished, and the stop record is
  published with the manifest, so the crash stays on record. A process
  killed from outside once its manifest is written leaves no stop record,
  and that run was a finished one already. Why: the training code takes a
  directory with a manifest for a finished run, whatever else it holds,
  while the entry of 2026-12-26 would make the same directory a failure.
  Once the adapter is on file, nothing the Failures rule guards against is
  in play: no run is made again, re-tuned or judged by its curves.
  `scripts/preference_runs.py` publishes such a run with both records, and
  reports any other stop record that lies beside a manifest.
- 2026-12-27, the six training runs: all six finished and none is a
  failure ([records](../results/preference/README.md)), so the stage goes
  on to the evaluation.
  - Session, 2026-12-27, started after the entry above was pushed: the
    rehearsal and then the six runs, all on image
    `im-dHDSp8A0CDBmQSL4czBARe`. No run left a stop record. Each DPO run's
    first logged rewards are 0, as the reference check requires, and no
    logged loss or gradient norm is a NaN or an infinity.

    | | Seed 17 | Seed 42 | Seed 2026 |
    | --- | ---: | ---: | ---: |
    | Optimizer steps, three epochs of the seed's pairs | 33 | 27 | 36 |
    | DPO: pairs per device / seconds of training | 2 / 999.6 | 2 / 817.1 | 4 / 1,221.1 |
    | Control: pairs per device / seconds of training | 4 / 384.3 | 4 / 315.1 | 4 / 402.9 |

  - Out of memory: DPO's runs of seeds 17 and 42 ran out of memory once, at
    4 pairs per device, and trained at 2 with 8 accumulation steps, as
    registered. Seed 2026's DPO run and the three controls trained at 4. Of
    the cases the entry of 2026-12-26 names under Halving, one therefore
    applies: in seed 17's DPO run an epoch's last micro-batch is short, and
    its pair weighs more than the others in that one step.
  - Entries left as the start has them, counted bit for bit from each saved
    adapter against its SFT start
    ([counts](../results/preference/training/unchanged.json)). Every
    adapter is saved in bf16, with 8,257,536 entries in its A matrices and
    9,175,040 in its B matrices:

    | Unchanged entries | Seed 17 | Seed 42 | Seed 2026 |
    | --- | ---: | ---: | ---: |
    | DPO, A matrices | 2,068,621 (25.1%) | 2,316,275 (28.1%) | 2,654,991 (32.2%) |
    | DPO, B matrices | 92,266 (1.0%) | 107,438 (1.2%) | 89,722 (1.0%) |
    | DPO, share of the adapter | 12.4% | 13.9% | 15.7% |
    | Control, A matrices | 233,418 (2.8%) | 225,140 (2.7%) | 245,386 (3.0%) |
    | Control, B matrices | 39,302 (0.4%) | 42,848 (0.5%) | 39,879 (0.4%) |
    | Control, share of the adapter | 1.6% | 1.5% | 1.6% |

    The entry of 2026-12-26 counted 20 percent of the A entries too large
    for DPO's rate to move. DPO left 25 to 32 percent of the A entries
    unchanged, and the control about 3 percent. The count does not say
    which entries those are. No setting changes for this.
  - What follows: Order's step 6, unchanged. None of the six is a failure,
    so the Failures rule leaves the primary reading to be run. No run is
    made again, and no setting changes because of these numbers.

#### The evaluation of 2026-12-27

- 2026-12-27, the evaluation: the primary reading is a loss. DPO did worse
  than continued SFT on the same chosen answers
  ([ladder](../results/preference/ladder.json)).
  - Session: the twelve runs of the [self-served
    note](self-served-runs.md#preference-stage-rows), on the image of
    2026-10-08, with all 912 requests completed. The script that computes
    the reading was committed before the first of them and has not changed.
  - Reading, DPO minus control on test C4 strong exact, paired by case. The
    interval excludes 0, 27 of the 40 cases are discordant and no seed
    points the other way (the seed guard, [post hoc](#when-this-was-written)
    to the SFT seeds' test scores, not to these):

    | | Difference [95% case bootstrap] | Cases DPO better / worse |
    | --- | --- | ---: |
    | Mean of three seeds | -0.217 [-0.313, -0.125] | 5 / 22 |
    | Seed 17 | -0.225 [-0.350, -0.113] | 2 / 19 |
    | Seed 42 | -0.250 [-0.375, -0.138] | 2 / 17 |
    | Seed 2026 | -0.175 [-0.313, -0.063] | 5 / 14 |

  - The preference ladder, described and never read:

    | Strong exact | Mean of three seeds | Seed 17 | Seed 42 | Seed 2026 |
    | --- | --- | ---: | ---: | ---: |
    | Base, one row | 0.063 [0.025, 0.113] | | | |
    | SFT | 0.396 [0.296, 0.492] | 0.338 | 0.375 | 0.475 |
    | DPO | 0.246 [0.158, 0.333] | 0.213 | 0.213 | 0.313 |
    | Control | 0.463 [0.350, 0.567] | 0.438 | 0.463 | 0.488 |

    Its steps: SFT minus base is the SFT headline's +0.333 [0.233, 0.433];
    DPO minus SFT is -0.150 [-0.246, -0.063], 6 cases better and 20 worse;
    control minus SFT is +0.067 [0.004, 0.129], 13 better and 7 worse. In
    each seed DPO is below the control both on the 28 items whose field list
    holds every gold field and on the other 52.
  - Guardrails, described and never read, on a row's 112 answers, each cell
    in the order of seeds 17, 42 and 2026:

    | | SFT | DPO | Control |
    | --- | ---: | ---: | ---: |
    | Over-abstention, of 80 ready items | 0.075 / 0 / 0.038 | 0.488 / 0.463 / 0.163 | 0.050 / 0 / 0 |
    | Answers that parse | 109 / 102 / 107 | 107 / 102 / 87 | 107 / 103 / 104 |
    | Answers cut at the token cap | 1 / 1 / 0 | 0 / 5 / 22 | 0 / 3 / 0 |
    | Mean completion tokens | 111.1 / 136.4 / 91.0 | 71.6 / 157.1 / 471.4 | 87.8 / 145.6 / 93.8 |
    | Slot match, of 16 needs_clarification items | 0.813 / 0.688 / 0.938 | 1.000 / 0.688 / 0.625 | 0.750 / 0.625 / 0.813 |
    | False-ready, of those 16 | 0.125 / 0.125 / 0.063 | 0 / 0 / 0.063 | 0 / 0.250 / 0.125 |
    | False-ready, of 16 not_expressible items | 0.375 / 0.375 / 0.313 | 0.250 / 0.188 / 0.188 | 0.313 / 0.375 / 0.375 |

    One answer holds a think tag, a closing one alone, where none was
    expected: the seed 42 control's to `mei-1008`.
  - Where DPO's answers went. These counts were made after the reading was
    known: they are post hoc and decide nothing
    ([counts](../results/preference/analysis.json)).
    - DPO asks. On 39, 41 and 26 of the 80 ready items it asked for
      clarification, 106 of 240 answers; the control did on 4, 0 and 1, and
      SFT on 6, 0 and 4. An ask is counted by the status in its text. Those
      that do not parse, 0, 4 and 13 of DPO's by seed and one each of SFT's
      and the control's in seed 2026, are malformed, so the over-abstention
      above leaves them out. Where DPO asked, the control has 42 exact and
      DPO none; on the other 134 the control has 69 and DPO 59. DPO's
      answers are silent-wrong less often, 44 of 240 to the control's 80,
      because fewer of them ran: of those that ran, 44 of 103 and 80 of 191
      were.
    - The request often says what DPO asks for. To `mei-1033`, "Can you pull
      every TCP packet sent from port 443, whatever flags it's carrying?",
      seed 17's DPO row answers "Which port number do you mean?"; its
      control is exact.
    - 6 of seed 42's answers and 23 of seed 2026's, all of them asks, lose
      the closing quote of their last key, as in `"intent_ir:null}`, and 4
      and 22 of them then run to the token cap. No other row has such an
      answer.
    - In 100 of the 491 pairs the prompt leaves a detail open, so the chosen
      answer asks, and the control trained on the same 100. In 34 of them,
      10, 20 and 4 by seed, the rejected answer does not ask: 23 are marked
      ready (3, 16 and 4), 10 not_expressible (7, 3 and 0) and 1 gives no
      status. 2 pairs prefer the reverse, and 2 a ready answer over one that
      gives no status. R4 had named the push before any sampling: it "pushes
      DPO toward asking, and the control feels no such push". In all but one
      pair the two answers share their text as far as the status. Where the
      status is the same too, its terms cancel in DPO's objective, so only
      the 38 pairs whose statuses differ act on it directly.
    - In the last full logging window of each DPO run, 80 pairs of its third
      epoch, the chosen answers' mean reward is -0.60, -0.45 and -0.31
      ([records](../results/preference/README.md)). At beta 0.1 that makes
      the right answers themselves, on average, 6.0, 4.5 and 3.1 nats less
      likely than the SFT start made them. The rejected ones fell much
      further, by 33 to 41, which is all the objective asks for, and the
      probability both gave up went to other answers. [Razin et al.
      (2024)](https://arxiv.org/abs/2410.08847) describe the effect as
      likelihood displacement.
    - So the likely account is that a few pairs taught DPO to ask, and that
      its objective, which rewards only the gap between the two answers, did
      not stop the right ones from losing probability. The counts fit it and
      do not test it; a test would need pairs without the asking ones, which
      this stage does not register.
  - Limits: one recipe an arm, each at its own learning rate, 5e-5 for DPO
    and 2e-4 for the control, on 138 to 180 pairs a seed, from template
    requests whose sampled answers were already 96 to 97 percent right. The
    result says that this DPO lost to its control here, not that DPO would
    with other pairs, another beta or another learning rate.
  - What follows: nothing is re-tuned, and no further seed or recipe is run,
    as Power registers for a null result. The stage ends here.
