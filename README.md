# DFilterForge

By [WeiGuang-2099](https://github.com/WeiGuang-2099).

An LLM writes a Wireshark display filter from a plain-English request. A pinned tshark 4.6.8 runs it on synthetic captures, where the dev and test labels come from the recipe that built each frame, never from a filter. A filter that fails to compile is easy to catch; one that compiles, runs and selects the wrong frames is not. DFilterForge calls that answer *silent-wrong*, and sends the frame that disproves it back to the model for one repair turn. The same verifier scores a small model fine-tuned here: on the frozen test requests, Qwen3-1.7B's strong-exact rate with typed intent and field context (C4) rises from 0.063 to 0.396 after supervised fine-tuning, the mean of three seeds, with 29 test cases better and 1 worse ([below](#fine-tuning-a-small-model)). Two generated sets, not compared with that test, ask how far the gain carries. Both use the training requests' own sentence templates and take their labels from their reference filters. By the registered rule the three-seed mean gains over the base model on each: +0.949 [0.922, 0.973], to 0.988, on new combinations of the training predicates, and +0.092 [0.051, 0.133], to 0.132, on nine fields no training answer used ([below](#does-the-gain-carry-past-the-training-fields)). Part of what holds the second set back seems to come from the training prompts: in about half of those whose answer is a filter, the field list misses a field the answer uses. New adapters trained on completed lists answer 0.393 of that set's requests right where the prompt lists every needed field, up from 0.182, and pay for it on the frozen test, 0.271 down from 0.396 ([below](#do-the-incomplete-training-lists-teach-that), post hoc as a design). Trained further with direct preference optimization (DPO) on pairs of a right and a wrong answer, as the verifier marked them, the three adapters did worse on the frozen test than with more supervised training on the right answers alone, 0.246 against 0.463 ([below](#does-preference-training-add-anything)).

**[Live site](https://weiguang-2099.github.io/DFilterForge/)** | [Board](https://weiguang-2099.github.io/DFilterForge/board/) | [Training](https://weiguang-2099.github.io/DFilterForge/training/) | [What SFT fixed](https://weiguang-2099.github.io/DFilterForge/training/analysis/) | [Exhibits](https://weiguang-2099.github.io/DFilterForge/exhibits/) | [Methodology](https://weiguang-2099.github.io/DFilterForge/methodology/) | [Locked test result](docs/results/locked-test-v1.md) | [Protocol](docs/protocol.md) | [Usage](docs/usage.md) | [![CI](https://github.com/WeiGuang-2099/DFilterForge/actions/workflows/ci.yml/badge.svg)](https://github.com/WeiGuang-2099/DFilterForge/actions/workflows/ci.yml)

[![The Disproof Reel: tshark sweeps a probe capture and stops at frame 60, which disproves the model's filter](docs/media/reel.gif)](https://weiguang-2099.github.io/DFilterForge/)

On the frozen test split, four hosted models wrote 971 filters that compiled and ran, and **165 were silent-wrong** (counted by rule [`reel-v1`](docs/decisions/disproof-reel.md) over each pass's `scored/outcomes.jsonl`; per model [below](#results-per-model)). The 75 C4 answers (typed intent with field context) to ready gold that came back silent-wrong or invalid each got one more turn in three arms ([pool](docs/results/repair-pool/test.json)):

| Second turn | Repaired | repair@1 [95% case bootstrap] |
| --- | ---: | --- |
| Counterexample: the frames that disprove the filter, or the error it raised | **35 / 75** | 0.467 [0.347, 0.590] |
| Bare: "Your filter was incorrect." | 21 / 75 | 0.280 [0.161, 0.435] |
| Resample: the same prompt again | 4 / 75 | 0.053 [0.014, 0.113] |

Pooled over the four models and counted by case, all three arm comparisons are conclusive. Per model, the registered primary, counterexample against bare, reads only for qwen/qwen3.5-122b-a10b; the other three have too few discordant cases.

Every score here reads probe captures that end in 33 witness packets. Replayed without them, the verifier would pass 731 of those 971 answers as strong exact, and 11 of them are silent-wrong ([exhibits](https://weiguang-2099.github.io/DFilterForge/exhibits/), [replay](docs/decisions/evidence/web/exhibits.json)).

Asked whether each of those 971 filters selects exactly the packets its request asks for, an LLM judge, deepseek/deepseek-v4-pro-0813 with thinking off, rated **58 of the 165 silent-wrong answers correct**, 8 of them among the 27 its own model wrote; tshark disproves each of the 165 with a frame. Shown the reference filter as well, it rated 62 correct, 3 of its own ([table](docs/results/judge-v2/table.json), [judge note](docs/decisions/judge-study.md), [figure](https://weiguang-2099.github.io/DFilterForge/methodology/#m-judge)).

## Fine-tuning a small model

Qwen/Qwen3-1.7B with thinking off, before and after supervised fine-tuning (SFT): QLoRA on [1,299 synthetic training rows](data/train/v1/manifest.json) labelled by pinned tshark on train-only captures, three seeds, the final checkpoint of each. The base model and the adapters were served by vLLM 0.21.0 on one Modal L4 and scored by the same scorer on the frozen test prompts. The estimator was [registered](docs/protocol.md#training-rules) before seeds 17 and 42 were scored ([headline](docs/results/sft-v1/headline.json)):

| Qwen/Qwen3-1.7B, test C4 | Strong exact [95% case bootstrap] | Minus base, paired by case | Cases better / worse |
| --- | --- | --- | ---: |
| Base | 0.063 [0.025, 0.113] | | |
| **SFT, mean of three seeds** | **0.396** [0.296, 0.492] | **+0.333** [0.233, 0.433] | 29 / 1 |
| SFT seed 17 | 0.338 [0.238, 0.450] | +0.275 [0.175, 0.375] | 19 / 1 |
| SFT seed 42 | 0.375 [0.263, 0.500] | +0.313 [0.200, 0.438] | 21 / 1 |
| SFT seed 2026 | 0.475 [0.338, 0.600] | +0.413 [0.288, 0.538] | 24 / 1 |

By the registered rule the mean's difference is a gain: its interval excludes 0, and 30 cases are discordant. Seed 2026, the only seed scored when the rules were written, is the best of the three. Split by field coverage, the mean is 0.464 on the 28 test items whose retrieved field list holds every gold field and 0.359 on the other 52, where the base model scores 0.143 and 0.019. Set against the hosted rows below case by case, the mean minus each is -0.042 [-0.188, 0.088] for qwen/qwen3.5-9b and -0.104 [-0.254, 0.046] for qwen/qwen3-32b, not separable on these 40 cases, and -0.217 [-0.358, -0.067] for qwen/qwen3.5-122b-a10b and -0.454 [-0.583, -0.333] for deepseek/deepseek-v4-pro-0813, both lower. The adapters were trained on compositions of exactly the 38 predicates the dev and test gold uses, so test asks them for unseen compositions of seen atoms, not for unseen fields, operators or values. Fields no training answer used have a set of their own ([below](#does-the-gain-carry-past-the-training-fields)).

Two fixes that need no training were tried on the same 40 ready test cases: with decoding held to the answer's JSON schema, the base model scores 0.088 [0.025, 0.163], and with 8 training examples in every prompt as well (few-shot), 0.100 [0.038, 0.163]. Both rows are post hoc, designed after every base and SFT test score was known. Paired by case and read by the registered rule, schema minus base is inconclusive, 0.025 [0.000, 0.063] with 2 cases better and 0 worse, as is few-shot minus schema, 0.013 [-0.088, 0.100] with 7 better and 5 worse, and the SFT mean minus few-shot is a gain, 0.296 [0.196, 0.404] with 26 better and 2 worse ([ladder](docs/results/sft-v1/ladder.json), [training page](https://weiguang-2099.github.io/DFilterForge/training/#tr-steps)). In a repair round, post hoc too, the three adapters' 125 silent-wrong or invalid test C4 answers went back once in each arm: 0 were repaired with the counterexample card, 2 when the model was told only that its filter was wrong, and 1 when the same prompt was sent again, a repeatability check rather than a second chance; no comparison, per seed or pooled, reads as a difference by the registered rule ([SFT repair pool](docs/results/repair-pool/test-qwen3-1.7b-sft.json)). The three Modal sessions that sent both rows and this round, dev passes included, billed USD 1.15 over the 1,121 requests the cost counts, USD 1.03 per 1,000; the committed runs' latencies sum to 0.99 GPU hours, USD 0.79 at the L4's USD 0.80 an hour, which leaves out the 224 requests of the two test passes reported not run ([cost](docs/results/sft-v1/cost.json)). Neither cost figure is a price for any other serving.

What changed answer by answer is on the [analysis page](https://weiguang-2099.github.io/DFilterForge/training/analysis/) ([analyses](docs/results/sft-v1/analysis.json)). Of the base model's 49 loud failures on test C4, filters refused before any packet is read and replies that are no valid Intent IR, 32 to 35 run under the three seeds: 14 to 18 of them exact, and 17 to 18 silently wrong. Each seed also made 10 to 17 of the base model's 26 silent failures exact. By the post hoc error classes [registered](docs/protocol.md#training-rules) for this analysis, defined after the base model's and seed 2026's test scores were known, the base model's silent failures most often leave out a field the reference tests (16 of 26), and the seeds' most often test one it does not (10 to 17 of 25 to 32).

### Does the gain carry past the training fields?

By the registered rule the adapters gain over the base model on two generated sets, both worded with the training requests' own sentence templates. On set A, new combinations of the training predicates, they answer nearly every request exactly; on set B, fields no training answer used, about one in eight.

The training answers use 38 predicates (a field, an operator and a value) on 22 fields. Set A (`seenfield`) combines those 38 in ways training never saw, and set B (`newfield`) combines 18 predicates on nine other fields, such as `udp.length` and `tcp.flags`. Each has 128 cases of two requests. The base model and the three adapters answered both on C4 in one session, with nothing retrained, under rules [registered](docs/protocol.md#field-generalization) before the first request ([reading](docs/results/field-v1/reading.json)):

| Strong exact, C4 [95% case bootstrap] | Base | SFT, mean of three seeds | Minus base, paired by case | Cases better / worse |
| --- | --- | --- | --- | ---: |
| Set A: training predicates, new combinations | 0.039 [0.016, 0.066] | **0.988** [0.979, 0.996] | **+0.949** [0.922, 0.973] | 128 / 0 |
| Set B: fields no training answer used | 0.039 [0.016, 0.063] | **0.132** [0.094, 0.169] | **+0.092** [0.051, 0.133] | 37 / 7 |

By the registered rule both differences are gains: each interval excludes 0, at least 10 cases are discordant (better or worse, not tied), and no seed points the other way (seeds 17, 42 and 2026: +0.945, +0.949 and +0.953 on set A, +0.125, +0.078 and +0.074 on set B). The two gains are not tested against each other: the sets share no case, and set A holds more negations. They also differ in phrasing, a fact looked up after the scores were known: every phrase set A uses for a predicate also occurs in the training requests, and none of set B's does.

On set B, 116 to 158 of each adapter's 256 answers test a field tshark does not know, most often `udp.len`, where the field is `udp.length`; the base model gives 16 such answers. In more than half of each adapter's, the prompt had listed every field the reference filter uses ([followed up below](#do-the-incomplete-training-lists-teach-that)). These counts were made after the scores were known. Such a filter is refused before any packet is read, so these failures are loud, not silent.

Neither set is compared with the frozen test above, whose requests were written case by case, not from templates. Both sets put their predicates into the training requests' eight sentence templates, so set A shows recombination in training's own wording, not how the adapters read a request worded another way. The sets' labels are the frames the reference filter selects, not labels written apart from it ([note](docs/decisions/field-generalization.md)).

### Do the incomplete training lists teach that?

In part, it seems, and completing the lists trades one kind of right answer for another. A C4 prompt lists 16 fields and says to use only those. The 16 come from a retriever that misses some, so in 540 of the 1,088 ready training rows the right answer uses a field its own list lacks. Three new adapters were trained on the same rows, by the same recipe, with every list completed. They answer more requests right where the prompt lists the new fields, and fewer on the frozen test:

| Strong exact, C4, mean of three seeds | SFT | SFT on completed lists | Difference, paired by case [95% case bootstrap] | Cases better / worse |
| --- | --- | --- | --- | ---: |
| Set B, the 145 requests whose list holds every needed field (primary) | 0.182 | **0.393** | **+0.211** [0.142, 0.280] | 39 / 1 |
| Frozen test, 80 ready requests (secondary) | **0.396** | 0.271 | **-0.125** [-0.196, -0.054] | 5 / 19 |

The other primary reading asks how far a model uses a field because the list holds it. Every set B request was asked again with its needed fields turned over: the listed ones left the list, the missing ones entered it. The share of needed fields used when listed, less the share used when not, is 0.624 for the base model, 0.224 for SFT and 0.473 for the new adapters, **+0.249** [0.202, 0.289] over SFT. Fine-tuning had made the model lean on the list less, and completing the training lists gave part of that back. The price shows where the retriever misses a field that training had taught. The SFT adapters write such a field from memory, and the new ones often do not: on the 148 requests of set A with such a list they answer 51, 51 and 48 right by seed, where the SFT adapters answered 147, 145 and 146. Nor do unknown names go away. On all 256 requests of set A, answers with a field name tshark does not know go from 0, 0 and 1 by seed to 62, 61 and 46, every one where the list lacks a needed field, and on the 80 of the frozen test from 11, 8 and 8 to 19, 12 and 19.

The gain is not clean either. On the 145 requests of set B, answers with a field name tshark does not know fall from 61, 85 and 91 by seed to 9, 8 and 4, but silent-wrong answers rise from 48, 33 and 25 to 66, 73 and 78. Most of these now name the right field and get its value wrong: 156 of the 217 compare a TCP or DNS flags word with 0 or 1, nearly always where the request gives that word in hexadecimal, as no training request does. So do 46 of the new adapters' 171 right answers there, which agree with the labels although the value is wrong. A repair that needs no training, putting the nearest listed name in place of an unknown one, gives the SFT adapters 50, 41 and 45 right answers there, against 61, 54 and 56 for the new training. It loses no right answer anywhere, though it too turns refused filters into silent-wrong ones.

The study is post hoc as a design, since its question came from the counts above, but its nine readings were fixed before the new answers existed. It changes no row above, and the new adapters are no candidate to replace the SFT rows ([note](docs/decisions/list-consistency.md#result-2027-01-02), [readings](docs/results/list-consistency/reading.json)).

### Does preference training add anything?

No. Direct preference optimization (DPO) on the verifier's labels did worse than its control, and worse in every seed. Each SFT adapter answered new training prompts many times, and the verifier marked the answers right or wrong. A pair is one right and one wrong answer to the same prompt. From the same SFT adapter and the same pairs, DPO learned from both answers; the control went on with SFT on the right ones alone, for as many optimizer steps, so it shows what more training gives without the wrong ones. The reading, DPO minus control, was [registered](docs/protocol.md#preference-stage) before any pair existed, and its code was committed before these adapters saw a test prompt ([ladder](docs/results/preference/ladder.json)):

| Qwen/Qwen3-1.7B, test C4 | Strong exact, mean of three seeds [95% case bootstrap] | Seeds 17, 42 and 2026 | Asked for clarification when none was needed, 80 requests x 3 seeds ([post hoc](docs/results/preference/analysis.json)) |
| --- | --- | --- | ---: |
| SFT, where both start | 0.396 [0.296, 0.492] | 0.338, 0.375, 0.475 | 10 / 240 |
| **then DPO** | **0.246** [0.158, 0.333] | 0.213, 0.213, 0.313 | **106 / 240** |
| **then the control, more SFT** | **0.463** [0.350, 0.567] | 0.438, 0.463, 0.488 | 5 / 240 |

Paired by case, DPO minus control is **-0.217** [-0.313, -0.125], with 5 cases better and 22 worse, and -0.225, -0.250 and -0.175 by seed. By the registered rule that is a loss. Each arm minus SFT, -0.150 [-0.246, -0.063] for DPO and +0.067 [0.004, 0.129] for the control, is shown and, as registered, not read as a loss or a gain.

DPO learned to ask instead of answering. Asked for "every TCP packet sent from port 443", seed 17's DPO adapter replies "Which port number do you mean?" (`mei-1033`); its control's answer is exact. Over three seeds and the 80 requests that need no clarification, DPO asked in 106 of 240 answers. On the same requests, seed by seed, the control has 42 exact and DPO none; on the other 134 it is 69 to 59. DPO also gave fewer silent-wrong answers, 44 to the control's 80, but only because fewer of its answers ran.

The pairs are the likely cause. In 100 of the 491 the prompt leaves a detail open, so the right answer asks. In 34 of those the wrong answer does not ask, 23 of them answering outright, and only 2 pairs run the other way. The design note had named this push toward asking as a risk before any answer was sampled. The control, trained on the same 100 and never shown a wrong answer, asked in 5 of its 240. DPO's objective also rewards only the gap between the two answers: by the end of training all three adapters gave even the pairs' right answers less probability than SFT had. These counts were made after the result was known. They fit this account and do not test it ([counts](docs/results/preference/analysis.json), [note](docs/decisions/preference-stage.md#the-evaluation-of-2026-12-27)).

It is one recipe an arm, DPO at beta 0.1 and a learning rate of 5e-5 and the control at SFT's 2e-4, on 138 to 180 pairs a seed, from template requests the SFT adapters already answered 96 to 97 percent right, and nothing was re-tuned after the result. It does not show that DPO fails with other pairs or another recipe.

## One answer, end to end

Test item `mei-1038`, answered by qwen/qwen3-32b in condition C4. Rule [`reel-v1`](docs/decisions/disproof-reel.md), fixed before any test answer existed, picked it for the site; nobody chose it by hand.

```text
request    "I want every TCP segment with FIN set whose source port is 443, whether
           or not ACK is also set. Judge by the port alone; ..."
answer     (tcp.srcport == 443 && tcp.completeness.fin == true)
reference  tcp.flags.fin == 1 && tcp.srcport == 443
verdict    compiles, runs, selects nothing: on each of the 3 scored probes it misses
           the one labelled frame, a FIN+ACK from port 443 (frame 60 on semantic-37)
card       {"frames":[{"answer_matched":false,"frame":63, ... ,"should_match":true,
           "tcp.dstport":41197,"tcp.flags":["FIN","ACK"],"tcp.len":0,"tcp.srcport":443}]}
repair     (tcp.srcport == 443 && tcp.flags.fin == true)    strong exact on all 3 probes
```

`tcp.completeness.fin` is part of tshark's conversation-completeness field, not this segment's TCP flags. Of the 16 catalog fields retrieved for this prompt it was the only one named "FIN", and `tcp.flags.fin` was not among them ([prompt](docs/results/test-qwen3-32b-2026-09-26/prepared/C4.json)). Sources: [first answer](docs/results/test-qwen3-32b-2026-09-26/scored/receipts/C4/mei-1038.json), [predicate trace](docs/decisions/evidence/web/traces/test-qwen3-32b-2026-09-26/C4/mei-1038.json), [card](docs/results/test-qwen3-32b-2026-09-26/repair/plan.json) at `/items/15`, [repaired answer](docs/results/test-qwen3-32b-cx-2026-09-26/scored/receipts/C4/mei-1038.json).

## How it works

1. **Ask.** A hosted model answers with a display filter (C1, C2) or a typed intent that a compiler turns into one (C3, C4). C2 and C4 also see fields retrieved from the frozen tshark field catalog.
2. **Run.** tshark 4.6.8 runs the filter on three synthetic probe captures, each ending in witness packets that separate near-miss filters.
3. **Compare.** The same frames as the labels on all three probes, with no shortcut such as a copied address, is *strong exact*. Runs but selects other frames is *silent-wrong*. Fails to compile or run is *invalid*.
4. **Repair.** A silent-wrong or invalid C4 answer gets one more turn with a card from a fourth, unscored feedback probe: up to three frames where answer and labels disagree, with up to 13 header fields each, or the error the answer raised. The new answer is scored like the first.

## Results per model

An anchor and the three slot winners of a [dev bake-off](docs/decisions/model-bakeoff.md), at temperature 0, on 40 ready and 16 non-ready test cases with two paraphrases each. First answers were sent on 2026-10-01 and repair turns on 2026-10-05. Rows keep pool order; they are not a ranking.

| Model | C4 strong exact | Silent-wrong of ran, C1-C4 | C4 silent-wrong or invalid | Repaired: counterexample / bare / resample | Source |
| --- | ---: | ---: | ---: | ---: | --- |
| qwen/qwen3-32b | 40/80 | 49/234 | 28 | 16 / 14 / 1 | [scored](docs/results/test-qwen3-32b-2026-09-26/scored/summary.json), [repair](docs/results/test-qwen3-32b-2026-09-26/repair/summary.json) |
| qwen/qwen3.5-9b | 35/80 | 51/205 | 15 | 6 / 3 / 1 | [scored](docs/results/test-qwen3.5-9b-2026-09-26/scored/summary.json), [repair](docs/results/test-qwen3.5-9b-2026-09-26/repair/summary.json) |
| qwen/qwen3.5-122b-a10b | 49/80 | 38/258 | 20 | 9 / 2 / 0 | [scored](docs/results/test-qwen3.5-122b-a10b-2026-09-26/scored/summary.json), [repair](docs/results/test-qwen3.5-122b-a10b-2026-09-26/repair/summary.json) |
| deepseek/deepseek-v4-pro-0813 | 68/80 | 27/274 | 12 | 4 / 2 / 2 | [scored](docs/results/test-deepseek-v4-pro-0813-2026-09-26/scored/summary.json), [repair](docs/results/test-deepseek-v4-pro-0813-2026-09-26/repair/summary.json) |

Silent-wrong of ran sums C1 to C4 of the [compile validity table](docs/results/locked-test-v1.md#compile-validity-silent-wrong-and-over-abstention). Every table, interval and registered comparison is in the [locked test result](docs/results/locked-test-v1.md). Read as registered, except where marked post hoc:

- **Pooled by case (secondary):** all three comparisons are conclusive. Counterexample beat bare in 12 of 16 discordant cases (difference 0.187 [0.056, 0.301]) and resample in 21 of 23; bare beat resample in 13 of 13 ([pool](docs/results/repair-pool/test.json)).
- **Per model (primary, counterexample against bare):** conclusive only for qwen/qwen3.5-122b-a10b, 9 cases to 2 (0.350 [0.056, 0.636]). The other three have 4, 2 and 4 discordant cases, and a reading needs 10 ([per model](docs/results/locked-test-v1.md#comparisons-per-model)).
- **A negative result, kept:** on the baseline's primary, typed intent (C4) against a plain filter (C2) with the same field context, the four models show no consistent gain. By the registered rules, deepseek/deepseek-v4-pro-0813's C4 beat C2 in 9 of 11 discordant cases and qwen/qwen3.5-9b's C4 lost in 13 of 20, both beyond a rerun-noise bound measured on qwen/qwen3-32b only, and the other two are within it. Post hoc, rate limiting confounds the qwen/qwen3.5-9b loss, and with each interval required to exclude zero as well, no model shows a gain or a loss ([what this shows](docs/results/locked-test-v1.md#what-this-shows)).
- **Temperature 0 is not a repeat:** a second qwen/qwen3-32b pass with identical prompts and settings changed 39 to 46 of 112 answers per condition, so condition comparisons are read against that noise ([pair report](docs/decisions/evidence/aa-test-qwen3-32b-2026-09-26.json)).

## Why the numbers hold

- **Pinned tshark, no shell.** tshark is built from the official Wireshark 4.6.8 source after a SHA-256 check ([Dockerfile](Dockerfile)) and runs with no network, no Linux capabilities and no root. A filter reaches it as one argv element with `shell=False`, under time, output and frame limits ([runner](src/dfilterforge/runner.py)).
- **Dev and test labels never come from a filter, and near misses get caught.** CI runs every single-site mutant of each dev and test gold filter on the probes and fails on any survivor without a written waiver ([gate](scripts/probe_adequacy.py)). The witness packets were added after three wrong answers in the first dev run scored strong exact ([ablation 005](docs/ablations/005-probe-witnesses.md)).
- **Test set frozen before measured.** Test cases, gold and captures were frozen on 2026-09-26 ([freeze record](src/dfilterforge/held_out_freeze.json)), and the client refuses any test request the record does not admit, except the judge study's requests, which the protocol exempts. No model, seed or checkpoint was chosen on test scores. Answers were scored, and the hosted models' condition comparisons were read by discordant cases and rerun noise, under rules written into the [protocol](docs/protocol.md) before any test request; each repair round's arm comparisons were fixed before its test repair turns. Some later rules and analyses were written after test scores were known ([Limits](#limits)).
- **Replayable without a key.** Every answer is committed verbatim. CI re-scores every committed scored run under `docs/results` and every answer with a repaired field name, rebuilds the SFT headline, the baseline ladder, the field reading, the preference ladder, the list-consistency reading and the judge table from those scores and the session cost from the runs and the bills, re-derives every repair round and pool, and labels a subsample of the preference samples again and rebuilds their pairs and gate, with no network and no API key ([CI](.github/workflows/ci.yml)).
- **A site that cannot drift.** The site is a static export of the committed files and never calls a model; a Playwright test re-derives each value it shows from those files ([web site note](docs/decisions/web-site.md)).

## Status

- **SFT is measured, on the frozen test and on the two field sets.** The training set, [`data/train/v1`](data/train/v1/manifest.json), holds 1,299 rows (1,088 ready, 211 asking for clarification) whose labels are the frames pinned tshark selects with the gold intent on three train-only probes. No row's canonical filter or train-probe frame set equals a dev or test gold's, and no row shares an 8-word run with a dev or test request ([tests](tests/test_train_split.py)). Each seed's checkpoint is its final epoch, fixed before training, so none was chosen on dev or test ([training rules](docs/protocol.md#training-rules)).
- **Preference training is measured, and DPO lost to its control** ([above](#does-preference-training-add-anything)). It compares direct preference optimization (DPO) on verifier-labelled pairs with a continued-SFT control matched on steps and tokens, three seeds each. A pair holds a right and a wrong answer to one prompt, and each seed needs 100. Each SFT seed answered 749 new training prompts. They are new combinations of the training predicates in the training requests' own sentence templates, as set A's are, and the answers come from vLLM's offline engine, not from the server behind the test scores. The verifier labelled them: pinned tshark on the train-only captures, or, where a request leaves one detail open, whether the answer names exactly that detail as missing. The first sampling, on 2026-12-25, drew eight answers to a prompt at temperature 0.8. 97 to 98 percent were right, which left 64, 44 and 63 pairs for seeds 17, 42 and 2026 ([readings](docs/results/preference/sampling-1/readings.json)). The registered fallback for that case ran once, on 2026-12-26: 16 answers at temperature 1.0, which gave 173, 138 and 180 pairs ([readings](docs/results/preference/sampling-2/readings.json)). Both arms trained on those on 2026-12-27, all six runs finished ([records](docs/results/preference/README.md)), and the six adapters answered the frozen test the same evening. The first sampling's answers also feed a registered gate for GRPO, reinforcement learning on the verifier's pass or fail. GRPO training is not funded here; the gate only asks whether it would have a signal, that is, how often the eight answers to a prompt disagree. It reads No-Go: they disagree on 0.085, 0.061 and 0.085 of the prompts, every 95% interval below the threshold of 0.30. The pool, pairs, recipes and reading, with the rule that no seed may point the other way, were registered after every test score was public and before any preference-stage request ([preference stage](docs/protocol.md#preference-stage)). Set A's result then prompted an amendment, also before any such request: a second pool of the same requests in a hosted model's words, and a secondary reading on its held-out side ([reworded requests](docs/decisions/preference-stage.md#reworded-requests-amendment-of-2026-12-23)). Both of its pilots failed on 2026-12-25: 32 and then 43 of 90 rewordings were kept where 45 were needed, and 3 of each were wrong. So there was no second pool, and the stage ran as first registered but for two small changes to its sampling ([what happened](docs/decisions/preference-stage.md#results-and-corrections)).
- **Training on completed field lists is measured, and it is a trade** ([above](#do-the-incomplete-training-lists-teach-that), post hoc as a design). [`data/train/lcs-v1`](data/train/lcs-v1/sft-manifest.json) holds the same 1,299 rows with 681 of their field lists completed, 842 names put in, and the SFT recipe trained one adapter per seed on it on 2027-01-01 ([records](docs/results/lcs-v1)). The same day the new adapters answered the dev, test and field-set prompts, and the base model, the SFT adapters and the new ones answered both field sets under flipped lists. Those lists are built from the reference answers, so no score under them is a candidate system's.
- **Spend recorded here:** USD 21.52, summed before rounding. The 57 hosted model runs, dev and test, charged at most USD 2.38, the sum of `charged_usd_upper_bound` over their `run_manifest.json` files; the [locked test result](docs/results/locked-test-v1.md) itemizes the test phase. The judge study's two dev checks and its test study charged at most USD 0.95, the same sum over their three `manifest.json` files ([judge note](docs/decisions/judge-study.md#outputs)). The two rewording pilots charged at most USD 0.21 (manifests of [pilot 1](docs/results/reword/pilot-1/manifest.json) and [pilot 2](docs/results/reword/pilot-2/manifest.json)). Modal billed USD 17.99 for the self-served base model, the three SFT training runs, the adapters' passes, seed 2026's test rerun, the schema and few-shot rows, the adapters' repair round, the eight field runs, the preference stage's two samplings, its six training runs with their rehearsal and its twelve evaluation runs, and the list-consistency study's three training runs and 26 evaluation runs, an app of 2026-10-29 that sent none of these runs' requests included ([self-served note](docs/decisions/self-served-runs.md#measured)).

## Reproduce

Docker in Linux container mode. No API key; nothing below calls a model. In Git Bash, prefix each line with `MSYS_NO_PATHCONV=1`.

```sh
docker compose --profile pilot build lab
docker compose --profile dev build test
docker compose --profile pilot run --rm lab score --run-dir /workspace/results/test-qwen3-32b-2026-09-26 --check --code-revision "$(git rev-parse HEAD)"
docker compose --profile pilot run --rm lab repair-pool --results-dir /workspace/results --split test --check --code-revision "$(git rev-parse HEAD)"
docker compose --profile dev run --rm test
```

In order: build tshark from source into the no-network lab image, and the test image; replay qwen/qwen3-32b's committed test answers through tshark and check them against the committed scores; derive the pooled repair numbers above again from the committed rounds; run the test suite. Single local cases, the field catalog, the semantic benchmark, a paid model run and the local site are in [docs/usage.md](docs/usage.md).

## Limits

- Results hold for Wireshark 4.6.8 and synthetic IPv4 TCP/UDP/DNS captures. They say nothing about real traffic ([claim boundary](docs/protocol.md#claim-boundary)).
- 40 ready test cases is small. A model's discordant cases cannot exceed its triggered cases (20, 11, 16 and 9, in table order), so per-model repair readings are weak, and the rerun-noise bound was measured on qwen/qwen3-32b only.
- Rate limiting (HTTP 429) left 20 ready C1 items of deepseek-v4-pro-0813 and 3 ready C4 items of qwen3.5-9b without an answer; they score as failures. deepseek-v4-pro-0813's repair turns were served by NextBit, its first answers by DeepInfra.
- 21 of the 35 counterexample repairs hold a value their card showed for that field, such as `tcp.dstport` 443 or `ip.ttl` 64, and count as repaired. A copied host address or ephemeral port would score as a shortcut; none did ([limits](docs/results/locked-test-v1.md#limits)).
- The training set recombines the 38 predicates the dev and test gold uses, so the test can show unseen compositions, not unseen fields, operators or values. Set B adds nine fields, but six of them did reach training prompts as retrieved candidates, never as an answer.
- The field sets' cases hold only if their template wordings are right, and their probes were not designed for set B's fields, so an answer there that is wrong elsewhere can still score as exact ([limits](docs/decisions/field-generalization.md#limits)). The base row lost one set A item, whose reply was larger than the client accepts; it scores as a failure, which adds at most 0.004 to set A's difference.
- The study of completed training lists compares adapters on the very requests its question came from: if chance made the SFT adapters look worse there than they are, the new ones look better for that alone. It has three adapters a side, one retriever and nine new fields, and it does not separate the three things that changed in the training prompts at once: the contradiction gone, the missing names put in and as many low-ranked ones left out. Three replies of the base row under flipped lists were larger than the client accepts and score as failures ([limits](docs/decisions/list-consistency.md#limits)).
- The SFT interval, and DPO's against its control, resample the 40 cases with the adapters fixed. SFT's spread between seeds, 0.338 to 0.475, is shown as three rows rather than folded in, and a second pass of seed 2026 on the same stack, in a later session, changed 33 of its 448 answers and flipped none of the 40 ready C4 cases ([pair report](docs/decisions/evidence/aa-test-qwen3-1.7b-sft-s2026-2026-10-07.json)).
- The adapters were trained on C4 prompts only, so their C1 to C3 scores are untrained conditions. Seed 42's dev pass lost 26 C1 answers to a Modal preemption; they score as failures.
- The judge study asked one judge, deepseek/deepseek-v4-pro-0813, with thinking off, on one provider at temperature 0. Its counts are over answers, not cases, with no interval, and a strong-exact filter it rates incorrect is a disagreement, not a proven judge error, since strong exact holds on three probes ([limits](docs/decisions/judge-study.md#limits)).
- Later rules and analyses, among them the replay without witness packets, the judge study's rules, the SFT headline's estimator, the SFT mean's comparison with the hosted models, the answer-by-answer analysis, seed 2026's second pass, the study of completed training lists and the interval requirement in the C4-against-C2 reading, were written after some or all of the test scores they read were known. The judge study's rules came before any judge test request, and the list study's readings before any answer of its new adapters.
- No CI step checks the locked test page itself, only the files it cites.

## Safety boundary and license

The site serves committed, curated captures only. Do not expose tshark or arbitrary capture upload to the public internet.

MIT ([LICENSE](LICENSE)). The Docker images build tshark from the Wireshark 4.6.8 source (GPL-2.0-or-later), and the frozen field catalog derives from that build ([NOTICE](NOTICE)).
