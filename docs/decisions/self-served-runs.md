# Self-served runs

## Question

No hosted provider serves Qwen/Qwen3-1.7B with our adapters, so the small
model's rows are served by us. What stack serves them, which run ids answer
which prompts, and what happens when a run stops? The protocol (Models,
amended 2026-10-07) makes this note part of it; it was written on
2026-10-07, before any self-served request.

## Stack

Every self-served row, the base model and each SFT adapter, runs on this
one stack. `modal/serve_vllm.py` holds it and `tests/test_modal_glue.py`
checks it against this note and `training/train_sft.py`.

- Server: vLLM 0.21.0's OpenAI-compatible server on Modal, one L4 per
  container, at most one container, scale to zero after 5 idle minutes.
  The image is Modal's vLLM example's: `nvidia/cuda:12.9.0-devel-ubuntu22.04`
  with Python 3.12 and `vllm==0.21.0`.
- Model: `Qwen/Qwen3-1.7B` at `70d244cc86ccca08cf5af4e1e306ecf908b1ad5e`,
  weights and tokenizer (which carries the chat template), the commit
  `training/train_sft.py` pins, in bf16.
- Thinking: off by the server's default,
  `--default-chat-template-kwargs '{"enable_thinking": false}'`. The client
  sends no switch, so no prepare-hashed file changes, and the server renders
  each request as `render_prompt` in training does. vLLM runs without a
  reasoning parser, so a reply carries no reasoning reading and the
  `--gate-first` gate reads `uncontrolled`; it can never stop these runs, and
  thinking off rests on the server flag this note records.
- Adapters: `--enable-lora --max-lora-rank 16` on every row, the base rows
  included, so base and adapter rows share the flags. Seed s's adapter
  (`sft-v1-s<s>/adapter` on the Modal volume `dfilterforge-adapters`) is
  served as `qwen3-1.7b-sft-s17`, `qwen3-1.7b-sft-s42` or
  `qwen3-1.7b-sft-s2026` once its run manifest is there. The adapters were
  trained on the nf4-quantized base and are served on the bf16 base.
- Auth: Modal documents that its proxy refuses every request, on every
  path, that lacks a Proxy Auth Token of the owner's workspace, with 401
  and before a container starts; the call step sends the token as its
  bearer key. vLLM checks no
  key. The owner stops the app at the end of every session, so none stays
  deployed between them.
- Training: `modal/train_sft.py` runs `training/train_sft.py` unchanged on
  the same GPU type, in the training lock's cu126 environment.

Why one L4: it is the cheapest Modal GPU with bf16 and 24 GB (USD 0.80/h
against 1.10 for an A10; a T4 has no bf16), the bf16 weights (3.4 GB) and
the 4-bit QLoRA run both fit, and its dense bf16 rate is about an A10's, so
training costs less on it. Decoding is memory-bound and an L4 has half an
A10's bandwidth, so a pass takes longer; at the prompt and answer sizes
the hosted runs measured, a test pass should still take under an hour.
Prices: modal.com/pricing, 2026-10-07.

Why vLLM 0.21.0: it is the version Modal's vLLM example pins on that image
(modal.com/docs/examples/vllm_inference, read 2026-10-07), and every option
above is in its serve documentation (docs.vllm.ai/en/v0.21.0/cli/serve/).
Newer releases exist (0.31.0, 2026-10-05); what matters is that every row
uses the same one.

## Settings and caps

Each run sends the hosted runs' settings ([test-run
registry](test-runs.md), Settings) with `openrouter` null: temperature 0,
seed 17, max_output_tokens 2048, JSON mode, a 120 s timeout, and the call
options `--gate-first --max-attempts 3 --min-interval-seconds 1.0`. The
config is `modal/call-config.json` with the server's URL filled in and, for
an adapter row, the adapter's name as `model_id`; the filled copies stay
under the ignored `artifacts/modal/`.

Prices are nominal, 0.01 USD per million input and output tokens, because
`CallConfigV1` refuses zero prices; the run manifests' spend figures are
therefore not costs. The real cost is GPU time, read from Modal's usage page
and recorded per run below. Caps, also nominal, are 0.05 for a dev pass and
0.10 for a test pass: above the pre-request bound of every request at three
attempts (0.026091 and 0.073875), so no pass stops on budget. The real
bound is the Modal workspace budget.

## Prompts

- Dev: `dev-qwen3-1.7b-2026-10-07`, prepared at 637c788 in the test image,
  back to back with the test set; `prepare.json` SHA-256 prefix
  `8fb6a03c34f4`. Its four prompt files are byte-identical to
  `docs/results/dev-qwen3-32b-2026-09-26/prepared`, the bake-off's dev
  prompts.
- Test: `test-qwen3-1.7b-2026-10-07`, 112 items, top-k 16; `prepare.json`
  SHA-256 prefix `5dedf73169f6`, admitted 14th in
  `src/dfilterforge/held_out_freeze.json`. Its `prepared/C1.json` to
  `C4.json` are byte-identical to the frozen test prepare's, with the same
  items, catalog and system prompt digests. A new prepare was needed: the
  frozen one records model-side digests that `scripts/model_run.py` and
  `src/dfilterforge/generation.py` no longer match, and its call is refused
  with `prepare_code_mismatch`.

Both are seeded in `docs/results/<id>/` (`prepare.json`, `prepared/`). Every
row answers these two prompt sets: the call step writes each run to
`runs/<run id>` inside the owner's copy `artifacts/model-eval/<id>`, and a
run id only has to name the prepare's split, so one admitted test prepare
serves all four test rows. Before an adapter row's first call its results
directory is seeded with the same files and committed, so `publish` refuses
a pass that answered other prompts.

## Runs

| Row | Dev run id | Test run id | `model_id` |
| --- | --- | --- | --- |
| base | `dev-qwen3-1.7b-2026-10-07` | `test-qwen3-1.7b-2026-10-07` | `Qwen/Qwen3-1.7B` |
| SFT seed 17 | `dev-qwen3-1.7b-sft-s17-2026-10-07` | `test-qwen3-1.7b-sft-s17-2026-10-07` | `qwen3-1.7b-sft-s17` |
| SFT seed 42 | `dev-qwen3-1.7b-sft-s42-2026-10-07` | `test-qwen3-1.7b-sft-s42-2026-10-07` | `qwen3-1.7b-sft-s42` |
| SFT seed 2026 | `dev-qwen3-1.7b-sft-s2026-2026-10-07` | `test-qwen3-1.7b-sft-s2026-2026-10-07` | `qwen3-1.7b-sft-s2026` |

An outage re-run adds `-r2` after the tag, before the date
(`dev-qwen3-1.7b-r2-2026-10-07`, `test-qwen3-1.7b-sft-s2026-r2-2026-10-07`).

## Rules

- Each row answers dev first. It answers the frozen test prompts only if
  its dev run is complete, every item settled after its resumes. This is
  fixed now, before any score, and no dev score decides it.
- Items left pending by transient failures (HTTP 5xx, including the 503 a
  scaled-down server returns, 408, 429, a timeout or a transport error) are
  sent again by the same command with `--resume`.
- A resume refuses a new endpoint host (`settings_changed`). A pass whose
  host changed (another app name, workspace or region), or that ends with
  no completed answer, is re-run once from scratch under its `-r2` id; if
  that fails too, the row is reported not run. A redeploy of the same app
  should keep the host, since the URL names the workspace, app and class.
- The base row and every adapter row use the stack above. A change of GPU
  type, dtype, vLLM version, image or model revision starts every row again
  under new run ids, registered here first.
- Scoring is offline in the lab container, as for every run. The adapter
  rows' C1 to C3 are marked untrained conditions and C4 is reported split by
  field coverage (protocol, Training rules).
- Added 2026-10-26, for every run sent from that day on. The call step now
  ends a pass at its first HTTP 5xx or 408, timeout or dropped connection,
  with `stop_reason` `transient_failure`, while an HTTP 429 is retried by
  the next pass as before. Such a pass is resumed with `--resume` once the
  server answers again, not re-run, so "ends with no completed answer"
  above means a run that holds no completed answer when the session stops
  calling it. Every reply must carry the fingerprint
  `vllm-0.21.0-84f508c7` and the deploy must reuse the image of
  2026-10-08; a run that breaks either is reported as such and not read.

## Seed 2026's test pass, sent twice

Added 2026-10-20, before its request. Seed 2026's adapter answers the
frozen test prompts a second time, so the repeatability of this stack is
measured once. When this was written every self-served row had been
scored, seed 2026's first test pass included (C4 strong exact 0.475); the
second pass changes no row, score, headline estimate or analysis.

- Run: `test-qwen3-1.7b-sft-s2026-passb-2026-10-07`, `model_id`
  `qwen3-1.7b-sft-s2026`, on the prepare `test-qwen3-1.7b-2026-10-07` in
  all four conditions (448 items), with the first pass's config, settings,
  endpoint host, call options and 0.10 cap, on the stack above. Its
  results directory is seeded with the prepare's files and committed with
  this text.
- Why seed 2026: its first test pass is the only adapter test pass that
  ran as one invocation with every item settled on its first attempt
  (2026-10-08, 10:28 to 10:45 UTC).
- Reading: `dfilterforge pair`, first pass first, reads the two passes as
  the hosted A/A pair is read: per condition, changed answers, changed
  outcomes, outcome transitions and flipped cases (ready cases whose
  strong-exact case mean differs). Its output is committed as
  `docs/decisions/evidence/aa-test-qwen3-1.7b-sft-s2026-2026-10-07.json`,
  and a CI test rebuilds it byte for byte. Pages quote the answers changed
  over all 448 items and the C4 cases flipped over the 40 ready cases, C4
  being the condition the adapter was trained on; the other conditions'
  counts stay in the report. The condition comparisons the report also
  prints are not read, as C4 against C2 is not read for adapters.
- Scope: the second pass is not a row. It is never pooled with the first,
  never scored into the headline or the analyses, never repaired, and it
  sets no noise bound for later training. The hosted A/A's 24-hour rule
  does not apply: the first pass ran on a container that had just answered
  seed 2026's dev pass, and the second starts cold, weeks later, so the
  pair measures whether the same image, adapter and greedy decoding give
  the same answers across sessions.
- Rules: every reply must carry the fingerprint `vllm-0.21.0-84f508c7`,
  and the deploy must reuse the image of 2026-10-08; a pass that breaks
  either is reported as such and not read as repeatability. Items left
  pending by transient failures are resumed with `--resume` under the
  rules above. A pass whose host changed, or that ends with no completed
  answer, is re-run once as
  `test-qwen3-1.7b-sft-s2026-passb-r2-2026-10-07`; if that fails too, the
  rerun is reported not run and its seeded directory is removed in the
  same commit.
- Expectation, not a claim: greedy decoding on an unchanged stack should
  change few answers or none. The counts are published as measured.

Result, 2026-10-20. The registration was pushed first: GitHub records the
branch `passb` created at 08:51:44 UTC, and PR #38 merged it into `main`
at 08:55:11 UTC. The pass ran from 11:03:49 to 11:19:46 UTC as one
invocation at source revision c9dddb8, each of its 448 requests settled on
its first attempt, and every reply carries the fingerprint
`vllm-0.21.0-84f508c7`. The session's script would have stopped on an
image build, and none happened, so the deploy reused the image of
2026-10-08. Prompts and settings were identical in every condition. The
second pass changed 33 of the 448 answers, and none of the 40 ready C4
cases flipped. The report,
[`evidence/aa-test-qwen3-1.7b-sft-s2026-2026-10-07.json`](evidence/aa-test-qwen3-1.7b-sft-s2026-2026-10-07.json),
holds the other conditions' counts, the outcome transitions, the items
whose outcome changed and the flipped cases. Greedy decoding on this
stack does not repeat itself exactly across sessions; for contrast, the
hosted A/A pair changed 39 to 46 of 112 answers per condition.

## Baseline rows

Added 2026-10-26, before their requests (protocol, Training rules, amended
2026-10-26; owner rulings of 2026-10-25 and 2026-10-26). Two rows of the
base model ask whether constrained decoding or prompting closes what
fine-tuning closed.
When this was written every self-served row had been scored on dev and
test (base test C4 strong exact 0.063, three-seed SFT mean 0.396), so both
rows are post hoc and labelled so.

| Row | Dev run id | Test run id |
| --- | --- | --- |
| base + JSON schema | `dev-qwen3-1.7b-schema-2026-10-26` | `test-qwen3-1.7b-schema-2026-10-26` |
| base + 8 examples + JSON schema | `dev-qwen3-1.7b-fs8-2026-10-26` | `test-qwen3-1.7b-fs8-2026-10-26` |

An outage re-run adds `-r2` after the tag (`test-qwen3-1.7b-fs8-r2-2026-10-26`).

- Prompts: each row answers the prepare named after its first run id,
  made at 32660dc in the test image and seeded in `docs/results/<id>/`;
  `prepare.json` SHA-256 prefixes `f8d348edb9d2` and `0e6c9e04df1a`
  (schema, dev and test) and `7eb5fee3c38f` and `b2477f881d92`
  (few-shot). The two test prepares are admitted 15th and 16th in
  `src/dfilterforge/held_out_freeze.json`. The schema prepares hold C4
  alone (`prepare --conditions C4`), and their `C4.json` are byte for
  byte the base row's (`7d4c9ec4`, `874e5166`), so that row differs from
  base only in how it decodes.
- Examples: the few-shot prepares (`--conditions C4 --few-shot`) put
  eight training examples in each prompt's INPUT_JSON as `examples`: the
  request and SFT target of rows of `data/train/v1/sft.jsonl.gz`
  (decompressed SHA-256 prefix `4677e902ebd4`), chosen by the words they
  share with the item's request (`word-overlap/1` in
  `dfilterforge.few_shot`), best last. The system prompt is unchanged,
  byte for byte the base row's and the SFT prompt's, so the row differs
  from the schema row only in that key. About nine in ten ready examples
  use a field outside the item's retrieved list, which the C4 clause tells
  the model to keep to; the SFT targets override that rule the same way
  (protocol, Training rules, amended 2026-10-06).
- Settings: the base row's config with `"response_schema": "typed-ir/1"`,
  as `artifacts/modal/qwen3-1.7b-schema.json`, so the server gets
  `response_format` `json_schema` with `dfilterforge.answer_schema`'s
  schema instead of `json_object`; every other setting, call option, cap
  and the endpoint host are the base row's. The schema follows the
  scorer's parser as far as JSON Schema can and names no field;
  `tests/test_answer_schema.py` lists where it is looser or stricter.
- Probe: after a wake and before the schema row's dev pass the session
  sends one request, dev `mei-0001`'s C4 prompt under the schema, which
  must come back with HTTP 200 and an answer the parser reads. A 503, a
  502 or a timeout means the server was not up, and the probe is sent
  again after another wake. Any other failure means neither row is run,
  and this note says why. The probe is not a run and its answer is
  never scored.
- Order: both dev passes, then each test pass only if its own dev pass
  settled every item.
- Reading (protocol): the schema row minus the base row, the few-shot row
  minus the schema row and the three-seed SFT mean minus the few-shot row,
  each paired by case on test C4 strong exact and read only if its
  interval excludes 0 and at least 10 cases are discordant. Outcome counts
  and the field-coverage split are shown and never read. The dev passes
  are pipeline checks.
- Cost: the session's Modal bill over the requests it sent, beside the GPU
  time the runs' latencies sum to at USD 0.80 an hour; both cover the
  repair round's runs too.

Corrected 2026-10-31, before the re-runs' requests (protocol, Training
rules, amended 2026-10-31; owner ruling of 2026-10-29). The dev passes
sent on 2026-10-28 showed a pipeline defect, not a result: the client sent
each request body through `canonical_json`, which sorts object keys, so
the schema reached vLLM with its properties in alphabetical order, and
xgrammar, vLLM 0.21.0's default grammar engine, emits them in declared
order. Once an answer opened with `schema_version` and `status`, only
`not_expressible` could follow, and both dev passes wrote the object
`{"schema_version": "1.0", "status": "not_expressible"}` on all 80 items
(c3374bf): one answer each, where the base row gave 40 different answers
to the schema row's 40 prompts. The client now encodes the body with each
object's keys in the order the code built them (`_encode_body` in
`dfilterforge.model_client`, 548084b), and `tests/test_model_client.py`
checks the order the server receives. Before this text, the body the
corrected client sends for the probe was compiled offline as vLLM 0.21.0
compiles it, with xgrammar 0.2.8 (vLLM 0.21.0 allows any xgrammar from 0.2
to before 1.0, and the server image's own version is not recorded):
`ready`, `needs_clarification` and `not_expressible` can each follow the
prompt's opening, and it admits the same 22 of the base row's 40 dev C4
answers as the schema in declared order, where the sorted body admits
none. Both rows run again:

| Row | Dev run id | Test run id |
| --- | --- | --- |
| base + JSON schema | `dev-qwen3-1.7b-schema-ord-2026-10-26` | `test-qwen3-1.7b-schema-ord-2026-10-26` |
| base + 8 examples + JSON schema | `dev-qwen3-1.7b-fs8-ord-2026-10-26` | `test-qwen3-1.7b-fs8-ord-2026-10-26` |

The tag `ord` names the one change, as `nb` named the frontier arms' new
provider ([repair note](repair-round.md), OD6), and the date stays the
rows' registration date. An outage re-run adds `-r2` after the tag
(`test-qwen3-1.7b-fs8-ord-r2-2026-10-26`).

- Prompts: each corrected row answers the prepare named after its first
  run id, made at 548084b in the test image with the 2026-10-26 commands
  and seeded in `docs/results/<id>/`; `prepare.json` SHA-256 prefixes
  `f9c2a947612e` and `a22465598c3d` (schema, dev and test) and
  `219677265037` and `64867837ab10` (few-shot). Each `prepared/C4.json` is
  byte for byte its 2026-10-26 counterpart (`7d4c9ec4`, `874e5166`,
  `79065612`, `21167efa`), and each manifest differs from its counterpart
  only in its id, creation time, source revision and the digests of
  `model_client.py` and `answer_schema.py`. The two test prepares are
  admitted 26th and 27th in `src/dfilterforge/held_out_freeze.json`, which
  leaves 5 of its 32 slots.
- Order: both dev passes, then each test pass only if its own dev pass
  settled every item and its completed answers are not all one string. A
  dev pass whose answers are all one string shows the 2026-10-28 defect
  again: its test pass waits for a later session, and the maintainer
  checks the pipeline first. It compares whole answers and reads no
  answer's status and no score.
- Unchanged: the schema, the settings and config, the caps, the endpoint
  host, the call options, the probe, and the reading above, which now
  reads the corrected runs.
- The 2026-10-26 runs: the two dev passes stay committed as the record of
  the defect and are not rows. The two test passes,
  `test-qwen3-1.7b-schema-2026-10-26` and
  `test-qwen3-1.7b-fs8-2026-10-26`, are reported not run. They were never
  published or scored, and the session scripts read them only for their
  census (item and attempt counts, run status, fingerprints, think blocks)
  and copied them into the owner's backups. They hold answers, so unlike
  OD6's DeepInfra runs, which held none and are committed as evidence,
  they stay out of the repository, unread, in the owner's ignored
  `artifacts/` and its backups. Their seeded directories are removed with
  this text, as a rerun reported not run is (Seed 2026's test pass, sent
  twice), since no call may answer them; their admissions, 15th and 16th,
  stay. Their requests were billed in the session of 2026-10-28; how they
  enter the cost, which may not open them, is ruled before the cost is
  written.
- No other row, number or rule changes.

Cost ruled 2026-11-09, before it is written (protocol, Training rules,
amended 2026-11-09; owner ruling of 2026-11-09):

- Sessions: 2026-10-28, 2026-10-31 and 2026-11-05, the `dfilterforge-vllm`
  apps `ap-gCT9ocTQKMTfTF5SLJER4I`, `ap-GP0X6i9el6rilY602ncFdg` and
  `ap-SQliMSGAdrKbVcwmGYI84B`, each bill read with `modal billing report`
  (hourly, local time, by resource) on 2026-11-09. The attempt of
  2026-10-27 never got a GPU and billed nothing. An app of 2026-10-29,
  `ap-oeAVuNiK99WrMlnHTKvJkL`, billed USD 0.0108 and sent none of these
  runs' requests, so the rule, which sums the sessions that sent them,
  leaves it out and the cost names it.
- Requests: the ones the committed runs of those sessions record
  (`requests_sent` in each run manifest), plus 224 for the two unread
  2026-10-26 test passes, their prompt count; their share of the
  2026-10-28 bill stays in it.
- GPU time: the committed runs' attempt latencies at USD 0.80 an hour,
  without the two unread passes, which the cost says.
- Not counted: the schema probes and the requests that woke the server,
  though billed.

## Repair round

Added 2026-10-26, before its first request (protocol, Repair, amended
2026-10-26; owner rulings of that day). The three SFT adapters' test
passes are repaired with the hosted round's trigger, arms and cards, and
first their dev passes, as a pipeline check never read as an effect. When
this was written every 1.7B score, seed 2026's second test pass and the
hosted round's results (pooled test repair@1: counterexample 35 of 75,
bare 21, resample 4) were known, so the round is post hoc. Where this
restates the protocol, the protocol holds.

Plans, written by `lab repair` at 203f0f2 and committed with
`--check`, one per pass; every triggered item has a card, frames for a
silent-wrong answer and an error for an invalid one:

| Pass | Triggered | Silent-wrong / invalid | Cases |
| --- | ---: | ---: | ---: |
| `dev-qwen3-1.7b-sft-s17-2026-10-07` | 14 | 10 / 4 | 9 of 12 |
| `dev-qwen3-1.7b-sft-s42-2026-10-07` | 17 | 11 / 6 | 10 of 12 |
| `dev-qwen3-1.7b-sft-s2026-2026-10-07` | 15 | 10 / 5 | 10 of 12 |
| `test-qwen3-1.7b-sft-s17-2026-10-07` | 45 | 32 / 13 | 31 of 40 |
| `test-qwen3-1.7b-sft-s42-2026-10-07` | 44 | 32 / 12 | 30 of 40 |
| `test-qwen3-1.7b-sft-s2026-2026-10-07` | 36 | 25 / 11 | 26 of 40 |

The 125 test items are 58 distinct items in 36 of the 40 cases.

- Arm runs: the pass's id with `-res`, `-bare` or `-cx` before its date
  (`test-qwen3-1.7b-sft-s17-cx-2026-10-07`), and an outage re-run with
  `-r2` after the tag (`dev-qwen3-1.7b-sft-s2026-bare-r2-2026-10-07`):
  eighteen runs, 513 requests, 46 per arm on dev and 125 per arm on test.
  The nine dev arm prompt sets were written by `follow-up --plan --arm` at
  203f0f2 and are seeded in `docs/results/<arm id>/`.
- Settings: each arm sends its pass's config
  (`artifacts/modal/qwen3-1.7b-sft-s<seed>.json`), endpoint host and call
  options, under the caps above (0.05 dev, 0.10 test); `lab repair`
  refuses an arm whose settings or host differ from its pass.
- Order: in the session, the nine dev arm runs first (seeds 17, 42, 2026;
  resample, bare, counterexample within each), then the baseline rows.
  Meanwhile the dev arms are published and scored, the three dev rounds
  and the dev pool written and checked, and the dev round reviewed for
  defects. Only then are the nine test arm prompt sets prepared,
  committed, admitted in a commit of their own and pushed, and the test
  arm runs sent. If that point is not reached in the session, the test
  arms run in a later one.
- A dev defect is a refused follow-up, call, publish, score,
  `repair --check` or `repair-pool --check`, a reply with another
  fingerprint, or a think block. A low repair@1, malformed second turns
  or loops are results.
- Outages: as under Rules; a test `-r2` answers its arm's admitted
  prompt set and waits for a later session. An arm lost after its `-r2`,
  or sent across a host or image change, is not run under Rules; `lab
  repair` records only a gate stop as not run, so the owner rules how
  that round is summarized before its summary is written, and no seed
  pool is written while any seed has an arm not run.
- Reading (protocol): per seed, counterexample against bare (primary),
  counterexample against resample and bare against resample; the same
  three pooled over the seeds by case in
  `repair-pool/<split>-qwen3-1.7b-sft.json` (secondary). A comparison
  reads as a difference only if its interval excludes 0 and at least 10
  cases are discordant. The resample arm is shown as "the same prompt
  again (repeatability check)": seed 2026's second test pass repeated 34
  of its 36 triggered answers byte for byte and made none strong exact.
  No seed-against-seed, base or hosted comparison is read.
- Outputs: six `repair/plan.json`, eighteen arm runs, six
  `repair/summary.json` and `.md`, and
  `repair-pool/{dev,test}-qwen3-1.7b-sft.json` and `.md`.
- Limits: the adapters were trained on single-turn prompts, so bare and
  counterexample are four-message chats they never saw in training; the
  interval covers case sampling with the three adapters fixed; the spend
  columns of the repair summaries are nominal, never a cost.

## Preference stage rows

Added 2026-12-10, before their requests (protocol, Preference stage;
owner rulings of 2026-12-10 in the [preference-stage
note](preference-stage.md)). Six rows serve the preference stage's
adapters: for each SFT seed, the adapter after DPO and the adapter after
continued SFT, the control. When this was written every self-served row
had been scored on dev and test, the baseline rows and the repair round
included, so these rules were written after those scores; they change no
committed row. Where this restates the protocol, the protocol holds.

| Row | Dev run id | Test run id | `model_id` |
| --- | --- | --- | --- |
| DPO, seed 17 | `dev-qwen3-1.7b-dpo-s17-<date>` | `test-qwen3-1.7b-dpo-s17-<date>` | `qwen3-1.7b-dpo-s17` |
| DPO, seed 42 | `dev-qwen3-1.7b-dpo-s42-<date>` | `test-qwen3-1.7b-dpo-s42-<date>` | `qwen3-1.7b-dpo-s42` |
| DPO, seed 2026 | `dev-qwen3-1.7b-dpo-s2026-<date>` | `test-qwen3-1.7b-dpo-s2026-<date>` | `qwen3-1.7b-dpo-s2026` |
| Control, seed 17 | `dev-qwen3-1.7b-ctl-s17-<date>` | `test-qwen3-1.7b-ctl-s17-<date>` | `qwen3-1.7b-ctl-s17` |
| Control, seed 42 | `dev-qwen3-1.7b-ctl-s42-<date>` | `test-qwen3-1.7b-ctl-s42-<date>` | `qwen3-1.7b-ctl-s42` |
| Control, seed 2026 | `dev-qwen3-1.7b-ctl-s2026-<date>` | `test-qwen3-1.7b-ctl-s2026-<date>` | `qwen3-1.7b-ctl-s2026` |

`<date>` is 2026-12-27, the day the rows' prepares were made, as
2026-10-07 is for the rows above; the commit that seeded them wrote it
here. An outage re-run adds `-r2` after the tag
(`test-qwen3-1.7b-ctl-s42-r2-<date>`).

- Adapters: each seed's DPO and control adapters, each the one after its
  final step (protocol, Preference stage), trained from that seed's SFT
  adapter on the stack's GPU type and the nf4-quantized base, as the SFT
  adapters were, and served on the bf16 base, as they are, under the
  names above.
  `modal/serve_vllm.py` gains the six names and nothing else: every flag,
  `--max-lora-rank 16` included, stays.
- Prompts: one dev and one test prepare, C4 alone (`prepare --conditions
  C4`), named after the seed 17 DPO row's run ids, made in the test image
  and seeded in `docs/results/<id>/`. Each `prepared/C4.json` must be
  byte for byte its 2026-10-07 counterpart (`7d4c9ec4`, `874e5166`), so
  these rows answer the prompts the base and SFT rows answered. The test
  prepare takes one of the admission slots of
  `src/dfilterforge/held_out_freeze.json`, 27 of whose 32 are used as
  this is written, in a commit of its own pushed before its first
  request.
  The results directory of every run in this section, the four runs on a
  new image below included, is seeded with the prepare's files and
  committed before its first call. For these rows and those four runs,
  these two prepares replace "Every row answers these two prompt sets"
  (Prompts). Their C1 to C3 are not run; a later pass would be
  registered here first.
- Settings: the 2026-10-07 rows' config with the row's adapter name as
  `model_id`; every setting (temperature 0, seed 17, 2,048 output tokens,
  JSON mode), call option, nominal cap and the endpoint host as under
  Settings and caps.
- Order: in the evaluation session, every dev pass first: on a new image
  the four runs below, base and then the SFT seeds in turn, and then the
  six rows, seeds 17, 42 and 2026 in turn, DPO before control; then the
  gate below; then the test pass of every run that passed it, in the
  same order.
- Gate: a run's test pass is sent only if its dev pass settled every
  item, its 40 dev answers are not all one string, and the census
  passes: every reply carries the fingerprint the image rule below
  requires, no reply holds a think block, at least as many of its 40 dev
  answers parse under the C4 contract as the base row's did on
  `dev-qwen3-1.7b-2026-10-07`, and `/v1/models` lists all six adapters.
  A run that fails any of these keeps its test pass for the next
  session, and the maintainer checks the pipeline first; a defect is
  fixed by a correction named here, under new run ids. If none is found,
  the next session first resumes the run's dev pass under Rules, if items
  are still pending, until it settles every item, and takes the census
  again on that session's replies and its `/v1/models`. A dev pass not
  settled, a reply without the required fingerprint or holding a think
  block, and a `/v1/models` that lacks an adapter hold the test pass back
  in every session. The parse count and the one-string check hold it back
  only until the maintainer has found no defect: from then on, the test
  pass is sent in the first session in which the other items hold,
  whatever the run's dev answers showed. The gate reads no strong-exact
  outcome, and it can delay a test pass, never cancel it.
- Image: when the session's deploy reuses the image of 2026-10-08, which
  a deploy log with no image build shows, the rules above hold as
  written: every reply carries `vllm-0.21.0-84f508c7`, and the preference
  ladder (protocol, Preference stage) takes the base and SFT rows'
  2026-10-07 runs, served on that image. When the deploy builds a new
  image instead, two rules under Rules give way, for these six rows and
  the four runs below and nothing else. The rule added 2026-10-26
  that the deploy must reuse the image of 2026-10-08 and every reply carry
  `vllm-0.21.0-84f508c7` becomes: every run of the session uses that
  session's one image, and every reply carries the fingerprint the
  session's first reply carries. The rule that a change of image "starts
  every row again under new run ids, registered here first" becomes: in
  the same session, the base model and the three SFT adapters answer the
  new prepares again, dev first and under the gate above, as the runs
  below, registered now. Their 2026-10-07 runs stay published and
  unchanged, as does every reading of them, the SFT headline included.
  The four runs feed the preference ladder alone: on a new image it takes
  them in place of the 2026-10-07 runs, so that each of its steps pairs
  two runs of one image, and a step without two such runs is not shown.
  The baseline ladder and the memorisation ladder's test rung keep the
  2026-10-07 runs either way. The primary reading needs only the six new
  rows on one image. A change of GPU type, dtype, vLLM version or model
  revision is not covered and falls under Rules. If the six test passes
  cannot all be sent on one image, every run of this section answers
  again on a later session's image under new run ids registered here
  first.

| Run on a new image | Dev run id | Test run id |
| --- | --- | --- |
| base | `dev-qwen3-1.7b-img-<date>` | `test-qwen3-1.7b-img-<date>` |
| SFT seed 17 | `dev-qwen3-1.7b-sft-s17-img-<date>` | `test-qwen3-1.7b-sft-s17-img-<date>` |
| SFT seed 42 | `dev-qwen3-1.7b-sft-s42-img-<date>` | `test-qwen3-1.7b-sft-s42-img-<date>` |
| SFT seed 2026 | `dev-qwen3-1.7b-sft-s2026-img-<date>` | `test-qwen3-1.7b-sft-s2026-img-<date>` |

The tag `img` names the one change, as `ord` named the corrected client
(Baseline rows), and `<date>` is the new prepares'.

- Outages: as under Rules. A row lost after its `-r2` is not run, and
  then the primary reading is reported not run (protocol).
- Reading (protocol, Preference stage): the three-seed mean of DPO minus
  control on test C4 strong exact, under the seed guard; each seed's
  difference is shown and enters only through the guard, and every other
  comparison, the preference ladder included, describes. The dev passes
  are pipeline checks.
- Cost: each session's Modal bill, the sampling and training sessions'
  included, recorded under Measured.
- Added 2026-12-27, before any request of these rows, for two points the
  items above leave open. An item can be settled without a completed
  reply: the client refused the reply as too large, or its third attempt
  failed. It then records no fingerprint, so the gate and the image rule
  read "every reply" as every completed reply, as they did for the field
  runs of 2026-12-19, and the one-string check compares the completed
  answers. And Settings fix the endpoint host, so an `-r2` of these rows
  is sent to that host too: `scripts/preference_ladder.py` refuses a pass
  from another one, which would have to be registered here first.

Sent 2026-12-27. The registration and the test set's admission were on
GitHub first: hosted CI started on 3c36e5d, which holds both, at 10:39:14
UTC, the first dev request went at 10:45:24 UTC and the first test request
at 10:58:00 UTC. One session sent the twelve runs in the registered order,
the last ending at 11:43:25 UTC, each as one invocation at source revision
3c36e5d, and each of the 912 requests settled on its first attempt with a
completed reply. The deploy printed no image build, so it reused the image
of 2026-10-08: every reply carries `vllm-0.21.0-84f508c7`, and the
preference ladder takes the base and SFT rows' runs of 2026-10-07. The four
runs on a new image were not needed, and their seeded directories are
removed. The gate passed for all six rows: `/v1/models` listed the six
adapters before every pass, no row's 40 dev answers are all one string, and
39, 37, 33, 38, 36 and 37 of them parse, in the order sent, where the base
row's 28 is the floor. None holds a think block. One test reply does, a
closing tag alone, at the end of the seed 42 control's answer to
`mei-1008`. No pass met an outage, and none was resumed or sent again. The
reading is in the [preference-stage
note](preference-stage.md#the-evaluation-of-2026-12-27).

## Field generalization rows

Added 2026-12-19, before their requests (protocol, Field generalization;
owner rulings of 2026-12-19 in the [field-generalization
note](field-generalization.md)). The base model and the three SFT adapters
answer the two field sets, `seenfield` (A) and `newfield` (B), on C4.
When this was written every self-served row had been scored on dev and
test, and no model had answered a field case; these rules change no
committed row. Where this restates the protocol, the protocol holds.

| Row | Set A run id | Set B run id | `model_id` |
| --- | --- | --- | --- |
| base | `seenfield-qwen3-1.7b-2026-12-19` | `newfield-qwen3-1.7b-2026-12-19` | `Qwen/Qwen3-1.7B` |
| SFT seed 17 | `seenfield-qwen3-1.7b-sft-s17-2026-12-19` | `newfield-qwen3-1.7b-sft-s17-2026-12-19` | `qwen3-1.7b-sft-s17` |
| SFT seed 42 | `seenfield-qwen3-1.7b-sft-s42-2026-12-19` | `newfield-qwen3-1.7b-sft-s42-2026-12-19` | `qwen3-1.7b-sft-s42` |
| SFT seed 2026 | `seenfield-qwen3-1.7b-sft-s2026-2026-12-19` | `newfield-qwen3-1.7b-sft-s2026-2026-12-19` | `qwen3-1.7b-sft-s2026` |

2026-12-19 is the day both prepares were made. An outage re-run adds
`-r2` after the tag (`newfield-qwen3-1.7b-sft-s42-r2-2026-12-19`).

- Prompts: one prepare per set, C4 alone (`prepare --split seenfield
  --conditions C4`, and `newfield`), 256 items each, top-k 16, made in
  the test image at d3746a4 and named after the base row's run ids;
  `prepare.json` SHA-256 prefixes `9429278b6e21` (A) and `6c7c43a39ada` (B). Each
  takes an admission slot of `src/dfilterforge/held_out_freeze.json`, the
  28th and 29th of 32, in a commit of its own pushed before the first
  request. Every run's results directory is seeded with its set's prepare
  and committed before its first call. For these runs, the two prepares
  replace "Every row answers these two prompt sets" (Prompts).
- Settings: each row's config of 2026-10-07, so every setting (temperature
  0, seed 17, 2,048 output tokens, JSON mode, a 120 s timeout), price,
  call option and the endpoint host are those under Settings and caps,
  except the nominal cap: USD 0.10 per pass, as for a test pass, above
  the pre-request bound of every request at three attempts (0.056622 for
  A and 0.055677 for B), so no pass stops on budget.
- No dev pass: the four models passed their dev gate on 2026-10-08
  (Rules), and neither set has a dev part.
- Order: one session; the base row, then seeds 17, 42 and 2026, each
  answering A and then B.
- Gate: once the base row's pass on A is complete, the session goes on
  only if every reply carries the fingerprint the image rule below
  requires, no reply holds a think block, and `/v1/models` lists the
  three adapters. The gate reads no strong-exact outcome. If it fails, no
  other field pass is sent; the maintainer checks the pipeline, and a
  defect is fixed by a correction named here, under new run ids.
- Image: when the deploy reuses the image of 2026-10-08, every reply
  carries `vllm-0.21.0-84f508c7`, as the rule added 2026-10-26 requires.
  When it builds a new image, that rule gives way for these eight runs
  and nothing else: every run uses that session's one image, and every
  reply carries the fingerprint of the session's first reply. If the
  eight runs cannot all be sent on one image, all eight answer again on a
  later session's image under new run ids registered here first. A
  change of GPU type, dtype, vLLM version or model revision is not
  covered and falls under Rules.
- Outages: as under Rules. A run lost after its `-r2` is not run, and its
  set's reading is reported not run (protocol), the reason recorded in
  `docs/results/field-v1/not-run.json`, which the reading script reads.
- Reading (protocol, Field generalization): per set, the three-seed SFT
  mean minus base on C4 strong exact, under the seed guard; every other
  comparison describes.
- Cost: 2,048 requests, an estimated USD 2.1 at the measured USD 1.03 per
  1,000; the session's Modal bill is recorded under Measured.

Sent 2026-12-19. The registration and both admissions were on GitHub
first: hosted CI started on the admission commit 9638c30 at 08:37:48 UTC,
and the first field request went at 08:44:28 UTC. One session sent the
eight runs in the registered order, the last ending at 10:49:31 UTC, each
as one invocation at source revision 9638c30, and each of the 2,048
requests settled on its first attempt. The deploy printed no image build,
so it reused the image of 2026-10-08. One item was lost: the base row's
reply to `mei-2055` on `seenfield` came back with HTTP 200 after 33.6 s
but was larger than the 64 KiB the client accepts (`response_too_large`),
which is not retried and scores `provider_failed`. The other 2,047 replies
carry the fingerprint `vllm-0.21.0-84f508c7`, and none holds a think
block. A refused reply records no fingerprint, so the gate and the image
rule were applied to the completed replies only. The gate command in
`docs/usage.md` and `scripts/field_reading.py`, both committed before the
session, do the same, and so did the [baseline
ladder](../results/sft-v1/ladder.json) for the two rows of 2026-11-05,
which lost one item and two items this way under the same image rule. The
gate passed after the base row's pass on A, with the three adapters
listed. No pass met an outage, none was resumed or sent again, and no
`docs/results/field-v1/not-run.json` is written.

## List-consistency rows

Added 2026-12-31, before their requests and before the three training runs
behind them. The rows, their run ids, prompts, order, gate, outages and
readings are in the [list-consistency note](list-consistency.md), which also
says where the rules above hold. The server gains three adapters,
`qwen3-1.7b-lcs-s17`, `qwen3-1.7b-lcs-s42` and `qwen3-1.7b-lcs-s2026`, and
nothing else of the stack changes: same GPU type, dtype, vLLM version, flags
and image, and every completed reply must carry `vllm-0.21.0-84f508c7`. For
these rows that note's six prompt sets replace "Every row answers these two
prompt sets" (Prompts). They change no committed row.

Sent 2027-01-01. The registration, the scripts and the admissions were public
first: by the pushing clone's reflog the branch went to GitHub at 07:44:24
UTC, where a push to it starts no CI. Then the three trainings ran, seeds 17,
42 and 2026, and none is a failure: each took its 246 steps, and every logged
loss and gradient norm is finite. One session sent the 26 runs in the
registered order, the first request at 10:48:56 UTC and the last run ending at
15:45:46 UTC, each as one invocation at source revision 55fb4f8, and each of
the 5,576 requests settled on its first attempt. The gate passed for the three
new adapters: 37, 34 and 37 of their 40 dev answers parse, where the base
row's 28 is the floor. Three items were lost, all of the base row under the
flipped lists of `seenfield`: the replies to `mei-2002`, `mei-2055` and
`mei-2091` were larger than the 64 KiB the client accepts
(`response_too_large`) and score `provider_failed`. The other 5,573 replies
carry the fingerprint `vllm-0.21.0-84f508c7`. Two hold a think tag, a closing
one alone, at the end of the seed 17 list-consistent adapter's answers to
`mei-2613` under either list. No pass met an outage, none was resumed or sent
again, and no `docs/results/list-consistency/not-run.json` is written. The
readings are in the [list-consistency
note](list-consistency.md#result-2027-01-02).

## Measured

Each pass and each training run in the first table below ran on
2026-10-08, except adapter sessions 3 and 4, on 2026-10-18 and
2026-10-20; every pass records source revision e1f61bd, except
seed 2026's rerun in session 4, which records
c9dddb8. Costs are each Modal app's bill, from deploy or start to stop,
read with `modal billing report` (hourly, local time, by resource) on
2026-10-08 and again on 2026-10-18, whose rows are in
[`evidence/self-served/modal-billing-2026-10-07-to-18.json`](evidence/self-served/modal-billing-2026-10-07-to-18.json),
and for session 4 on 2026-10-20, in
[`evidence/self-served/modal-billing-2026-10-20.json`](evidence/self-served/modal-billing-2026-10-20.json);
the dev total equals the owner's reading of the usage page. The L4 share
at USD 0.80 an hour gives the GPU time. The estimates in `docs/usage.md`
put the base row's dev and test passes near USD 1 and the whole plan near
USD 7; Modal billed USD 5.16 in all from 2026-10-07 to 2026-10-20, the
failed first build and the rerun included, of which USD 4.87 before the
rerun.

| Run | Work | Total, USD | L4, USD (about) |
| --- | --- | ---: | ---: |
| `dev-qwen3-1.7b-2026-10-07` | 160 requests, each settled on its first attempt | 0.35 | 0.32 (24 min) |
| `test-qwen3-1.7b-2026-10-07` | 448 requests, each settled on its first attempt | 0.67 | 0.62 (47 min) |
| `sft-v1-s17` | 246 steps, 3 epochs, 3,057 s of training | 0.78 | 0.69 (52 min) |
| `sft-v1-s42` | 246 steps, 3 epochs, 3,006 s | 0.76 | 0.68 (51 min) |
| `sft-v1-s2026` | 246 steps, 3 epochs, 3,048 s | 0.78 | 0.69 (51 min) |
| Adapter session 1, 2026-10-08 | Seed 2026's dev and test passes, each item settled on its first attempt; the first passes of dev s17 (160 HTTP 503s) and dev s42 (134 answers, 26 HTTP 503s) | 0.63 | 0.59 (44 min) |
| Adapter session 2, 2026-10-08 | dev s17 resumed (160 answers); test s17 (292 answers, then 154 HTTP 503s and 2 HTTP 502s); dev s42's two resumes (26 HTTP 503s each); test s42 (234 answers, 214 HTTP 503s) | 0.63 | 0.58 (44 min) |
| Adapter session 3, 2026-10-18 | test s17 (156 answers) and test s42 (214) resumed, each on its first attempt | 0.26 | 0.24 (18 min) |
| Adapter session 4, 2026-10-20 | Seed 2026's test rerun: 448 requests, each settled on its first attempt | 0.29 | 0.27 (20 min) |

The adapter passes needed three sessions, and seed 2026's rerun a
fourth. In the first, dev s17's first pass found the server down and got
503 for every item. In the
second, Modal preempted the container at 21:44:09 local time, during test
s17; the replacement stopped 11 s after it came up at 21:51:48, and the
next was ready at 21:58:33. Every request in those gaps got 503 or 502,
and each spent one attempt, so seed 42's 26 dev C1 items failed three
times and score `provider_failed` under the rules above, while the 370
test items left pending kept two attempts each. On 2026-10-18 a first try
from one network sent nothing: the network reset
every TLS connection to `*.modal.direct`, no container started and
nothing was billed. The third session ran from another network, and
each call under a watchdog that would have stopped it at its first
failed answer. The fourth sent the rerun in one invocation, every item
on its first attempt. All 2,246 adapter answers, 1,056 of seed 2026's and
1,190 of seeds 17 and 42, carry the fingerprint `vllm-0.21.0-84f508c7`.

The first deploy from Windows failed in the image build until
`modal/serve_vllm.py` wrote its container paths as POSIX (PR #29); that
build cost under USD 0.01. The working deploy printed
`https://weiguang-2099--dfilterforge-vllm-server.us-east.modal.direct`
with Modal's proxy-auth marker. With the token, requests were answered 503
while the container started and 200 once vLLM listened. The first cold
start took about six minutes from deploy to the first answer, of which
vLLM's engine start took 249 s (78 s compiling, 36 s capturing CUDA
graphs). Every reply records the fingerprint `vllm-0.21.0-84f508c7`, and
no reply holds a think block. On all 608 dev and test items the served
prompt's token count equals a local render of the pinned template with
thinking off, which is 4 tokens longer than the thinking-on render; on
the 160 dev items it also equals hosted Qwen3-32B's count. Each seed's
run manifest and loss log are committed in `docs/results/sft-v1/`, with
the SHA-256 of each adapter's weights and config in `adapters.sha256`
(paths relative to `artifacts/sft/`, the copy of the
`dfilterforge-adapters` volume). They record the pre-registered recipe,
the final-step checkpoint and run-average train losses of 0.024, 0.023
and 0.023 (seeds 17, 42, 2026); the last logged losses are about 1e-4 per
target token, up to 8e-4 for seed 17.

The baseline rows and the 1.7B repair round took three sessions, one
`dfilterforge-vllm` app each. Their committed runs record source
revisions bffc33b (2026-10-28), b7877ca (2026-10-31) and da4b3e8
(2026-11-05). The sessions' bills were read with
`modal billing report` (hourly, local time, by resource) on 2026-11-09,
and their rows are in
[`evidence/self-served/modal-billing-2026-10-28-to-11-05.json`](evidence/self-served/modal-billing-2026-10-28-to-11-05.json).
Modal billed USD 1.15 for the three, over the 1,121 requests the cost
counts (Baseline rows), and the L4 share at USD 0.80 an hour gives the
minutes, as above. The attempt of 2026-10-27 never got a GPU and billed
nothing. An app of 2026-10-29, `ap-oeAVuNiK99WrMlnHTKvJkL`, billed
USD 0.0108 and sent none of these runs' requests, so the cost leaves it
out and names it. The exact sums, the cost per 1,000 requests and the
GPU time the committed runs' latencies sum to are in
[`results/sft-v1/cost.json`](../results/sft-v1/cost.json).

| Session | Work | Total, USD | L4, USD (about) |
| --- | --- | ---: | ---: |
| 2026-10-28, `ap-gCT9ocTQKMTfTF5SLJER4I` | The nine dev repair arm runs (138 requests), the two 2026-10-26 dev passes (80) and the two 2026-10-26 test passes reported not run (224, their prompt count): 442 requests | 0.27 | 0.25 (19 min) |
| 2026-10-31, `ap-GP0X6i9el6rilY602ncFdg` | The nine test repair arm runs: 375 requests | 0.27 | 0.25 (19 min) |
| 2026-11-05, `ap-SQliMSGAdrKbVcwmGYI84B` | The corrected baseline rows' dev passes (40 requests each) and test passes (112 each): 304 requests | 0.61 | 0.56 (42 min) |

The field generalization rows took one session, 2026-12-19, whose app was
up from 19:08:14 to 21:19:42 local time. Its bill was read with
`modal billing report` (hourly, local time, by resource) on 2026-12-22,
and its rows are in
[`evidence/self-served/modal-billing-2026-12-19.json`](evidence/self-served/modal-billing-2026-12-19.json);
a daily report showed nothing else billed from 2026-11-10 to 2026-12-21.
Modal billed USD 1.74, against the registered estimate of USD 2.1. The
requests that woke the server were billed too and are not among the 2,048.
This bill charges the L4 at USD 0.74 an hour, not the USD 0.80 of the
tables above: the hour from 19:30, with requests in flight for 59.7 of its
60 minutes, cost USD 0.740. The minutes below use 0.74.

| Session | Work | Total, USD | L4, USD (about) |
| --- | --- | ---: | ---: |
| 2026-12-19, `ap-7KuopOdIV4NkNoDB8lmxHs` | The eight field generalization runs, the base model and SFT seeds 17, 42 and 2026 on each set: 2,048 requests | 1.74 | 1.60 (130 min) |

The preference stage's first sampling ran on 2026-12-25 without the server:
`modal/sample_pool.py` runs vLLM's offline engine on the same image and GPU
type, in one app per seed. Its bill was read with `modal billing report`
(hourly, local time, by resource) on 2026-12-26, and its rows are in
[`evidence/self-served/modal-billing-2026-12-25.json`](evidence/self-served/modal-billing-2026-12-25.json);
a daily report showed nothing else billed in December but the session of
2026-12-19. Modal billed USD 1.19 in all, before the rows below are rounded,
against an estimate of USD 1.50 to 2. The minutes use USD 0.74 an hour, as
above, and agree with the start and end times in the runs' manifests.

| Session | Work | Total, USD | L4, USD (about) |
| --- | --- | ---: | ---: |
| 2026-12-25, `ap-QGHyfHY6JLkFhSxhzVYrLq` | SFT seed 17: the 40 self-check answers, 2,369 greedy answers and 18,952 samples | 0.39 | 0.35 (28 min) |
| 2026-12-25, `ap-RXXHlkg8kYYhgzjotxrWSo` | SFT seed 42: the same | 0.41 | 0.37 (30 min) |
| 2026-12-25, `ap-w2ecV2CZvUhyNzibLbN2oP` | SFT seed 2026: the same | 0.40 | 0.35 (29 min) |

The fallback sampling ran the same way on 2026-12-26, on the paired pool's
749 prompts alone. Its bill was read the same way that day, after the last app
had stopped, and its rows are in
[`evidence/self-served/modal-billing-2026-12-26.json`](evidence/self-served/modal-billing-2026-12-26.json);
the daily report again showed nothing else billed in December but the sessions
above. Modal billed USD 0.65 in all, before the rows below are rounded,
against an estimate of USD 0.70 to 0.80.

| Session | Work | Total, USD | L4, USD (about) |
| --- | --- | ---: | ---: |
| 2026-12-26, `ap-ZWT6v88yOUgtfjZtv2BqA9` | SFT seed 17: the 40 self-check answers and 11,984 samples | 0.22 | 0.20 (16 min) |
| 2026-12-26, `ap-0QWCSoaHjaiYPvy9MWJ7MI` | SFT seed 42: the same | 0.21 | 0.19 (16 min) |
| 2026-12-26, `ap-Q35XXWPDEcufM59HT9w64W` | SFT seed 2026: the same | 0.22 | 0.19 (16 min) |

The preference stage's rehearsal and its six training runs ran on 2026-12-27,
one app per command, through `modal/train_preference.py`. Their bill was read
the same way that day, after the last app had stopped, and its rows are in
[`evidence/self-served/modal-billing-2026-12-27.json`](evidence/self-served/modal-billing-2026-12-27.json);
the daily report again showed nothing else billed in December but the sessions
above. Modal billed USD 1.13 in all, before the rows below are rounded,
against estimates of under USD 0.2 for the rehearsal and under USD 2 for the
six runs. Each app's log names its run. The minutes include the start of the
container and the loading of the model; the seconds are the training alone,
from the runs' manifests.

| Session | Work | Total, USD | L4, USD (about) |
| --- | --- | ---: | ---: |
| 2026-12-27, `ap-2mmtq6v9WLgcoqdsOq34L4` | Rehearsal of DPO on seed 17: 2 steps | 0.04 | 0.03 (2 min) |
| 2026-12-27, `ap-OMej9J7VPp4DfeDi0IrlKJ` | Rehearsal of the control on seed 17: 2 steps | 0.02 | 0.02 (1 min) |
| 2026-12-27, `ap-rxawbbpV27fSTTqLnaeM7e` | `dpo-v1-s17`: 33 steps, 1,000 s of training | 0.28 | 0.26 (21 min) |
| 2026-12-27, `ap-Y5YR8z4HrFC7Y4ZxqrEsai` | `ctl-v1-s17`: 33 steps, 384 s | 0.10 | 0.09 (7 min) |
| 2026-12-27, `ap-eNo5aPiiBPuaaNloeisRJT` | `dpo-v1-s42`: 27 steps, 817 s | 0.21 | 0.19 (15 min) |
| 2026-12-27, `ap-ee051XtM1OFxY6fEdk7BVK` | `ctl-v1-s42`: 27 steps, 315 s | 0.08 | 0.07 (6 min) |
| 2026-12-27, `ap-ZdavLZmqeE1YvK8T09fHGx` | `dpo-v1-s2026`: 36 steps, 1,221 s | 0.29 | 0.26 (21 min) |
| 2026-12-27, `ap-UXdjdrbIxogy645lTSdVhY` | `ctl-v1-s2026`: 36 steps, 403 s | 0.10 | 0.09 (8 min) |
| 2026-12-27, `ap-obL39UiLSDYNDNNwSpclBF` | `dpo-v1-s17` started a second time, found finished and left as it was | 0.01 | 0.01 (under 1 min) |

The preference stage's evaluation session ran on the server that evening.
Its bill was read the same way that day, after the app had stopped, and its
rows are in
[`evidence/self-served/modal-billing-2026-12-27-evaluation.json`](evidence/self-served/modal-billing-2026-12-27-evaluation.json);
the daily report again showed nothing else billed in December but the
sessions above. Modal billed USD 0.84. No estimate was registered: at the
USD 1.03 per 1,000 requests measured before, the 912 would have come to USD
0.94. The minutes use USD 0.74 an hour, as above, and include the start of
the server.

| Session | Work | Total, USD | L4, USD (about) |
| --- | --- | ---: | ---: |
| 2026-12-27, `ap-5k7pNbBq91oi4eBPb7YlRT` | The twelve evaluation runs, the DPO and the control adapters of seeds 17, 42 and 2026 on the dev and the test prompts, C4 alone: 912 requests | 0.84 | 0.77 (62 min) |

The list-consistency study's three trainings and its evaluation session ran on
2027-01-01, one app per training, through `modal/train_sft.py`, and one
server. Their bill was read the same way on 2027-01-02, with no app running,
and its rows are in
[`evidence/self-served/modal-billing-2027-01-01.json`](evidence/self-served/modal-billing-2027-01-01.json);
the daily report showed nothing else billed from 2026-12-28 on. Modal billed
USD 6.12 in all, against the registered estimate of about USD 8: USD 2.10 for
the trainings, where 2.3 was expected, and USD 4.02 for the 5,576 requests,
USD 0.72 per 1,000 where 1.03 was assumed. The minutes use USD 0.74 an hour,
as above, and include the start of each container; the seconds are the
training alone, from the runs' manifests. The apps are matched to the seeds by
their order.

| Session | Work | Total, USD | L4, USD (about) |
| --- | --- | ---: | ---: |
| 2027-01-01, `ap-FuNz1ZYhzlZofpBDOP5hYe` | `lcs-v1-s17`: 246 steps, 3 epochs, 3,084 s of training | 0.71 | 0.64 (52 min) |
| 2027-01-01, `ap-wtfSlJYhmaPace1oGs0rY0` | `lcs-v1-s42`: 246 steps, 3 epochs, 2,998 s | 0.69 | 0.62 (51 min) |
| 2027-01-01, `ap-BOe2ct4Tc00Jb0c1fFsDD7` | `lcs-v1-s2026`: 246 steps, 3 epochs, 3,006 s | 0.70 | 0.64 (52 min) |
| 2027-01-01, `ap-RjuymebKETw80CmtjPP2qA` | The 26 list-consistency runs: the new adapters on dev, test and both field sets, and the base model, the SFT and the new adapters on both field sets under flipped lists, C4 alone: 5,576 requests | 4.02 | 3.70 (300 min) |

## Limits

- Only `vllm` is pinned in the server image; its other packages resolve when
  Modal first builds it, and Modal reuses that build while the image
  definition is unchanged. The owner records `/version` before each run.
- No test in CI compares vLLM's rendered prompt with training's token by
  token. A check on 2026-10-08 rendered all 1,299 training rows and all
  608 dev and test prompts with the pinned template, thinking off, and got
  the same token ids under transformers 5.18 (training), 5.19 and 4.57;
  vLLM renders adapter requests with the base model's tokenizer and
  template, not the copies in each adapter directory. That check came before
  the list-consistent training set and the field sets' prompts, flipped or
  not. The training image's own test renders every row of both training sets;
  it was run before the trainings of 2027-01-01 and is no step of the hosted
  CI. Nobody has rendered the field sets' prompts.
- Each run manifest records the endpoint host, which names the owner's
  Modal workspace. The host is public; by Modal's documentation a request
  to it without the token starts no container.
- The nominal prices make the call step's spend cap a formality here.
- Measured on Modal: the image, the deploy, the URL form, requests with
  the token, the cold start and the costs above. Not observed: a request
  without the token, which should get 401, and scale to zero, since each
  session was stopped by hand.
- The response parser accepts a reply that leaves `missing_slots` out but
  refuses an explicit `"missing_slots": null`, although the prompt says it
  is [] unless the status is `needs_clarification`. The base row wrote
  null in 14 of 40 C1 dev replies and 31 of 112 C1 test replies, and in
  no other condition; all were refused as malformed, 1 and 2 of them also
  cut at the token cap. Re-scored offline with null read as [] (lab image,
  pinned tshark, 2026-10-08; the unchanged replies reproduce the committed
  outcomes), 2 dev and 3 test items become strong exact: C1 `mei-0003`
  and `mei-0004` on dev, `mei-1005`, `mei-1039` and `mei-1071` on test.
  C1 strong exact would be 0.083 instead of 0 on dev and 0.088 instead of
  0.050 on test, and the test C2 - C1 difference 0.075 (7 cases against
  5) instead of 0.113 (8 against 3). The other rewritten replies become
  invalid, silent-wrong or false-ready, or stay malformed. No hosted reply
  wrote null, C4 is unaffected, and the scorer stays as it is for every
  row.
- The training manifests record no commit. The owner's checkout was
  `main` at e1f61bd during the session, and `training/` and `data/train/`
  are unchanged on `main` since PR #27 (9cf7ea1).
- Every row decodes greedily (temperature 0), as the protocol fixes for
  all models. The Qwen3 model card at the pinned revision suggests
  temperature 0.7, top_p 0.8 and top_k 20 for thinking-off use, and warns
  that greedy decoding can repeat endlessly in thinking mode. 7 of 160
  base dev replies and 18 of 448 base test replies ran to the 2048-token
  cap, the dev ones checked as loops. At temperature 0 vLLM ignores the
  model's generation_config sampling defaults.
- The base rows are served with `--enable-lora` and no adapter, as the
  stack requires; whether that changes any logit against a plain bf16
  serve is not measured.
