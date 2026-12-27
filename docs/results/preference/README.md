# Preference stage: samplings, training runs and result

The records of the [preference stage](../../decisions/preference-stage.md):
the three SFT adapters' answers to training prompts, the six training runs on
the pairs made from them, and what the six new adapters scored. Every sampled
answer here comes from vLLM's offline engine, a second inference path beside
the server that gave the published scores.

`ladder.json` is the result, from the evaluation session of 2026-12-27: the
registered reading, DPO minus control on test C4 strong exact over three
seeds, is -0.217 [-0.313, -0.125], a loss: DPO did worse than its control.
Beside it, shown without a verdict, are the rates of the base model, SFT, DPO
and the control, the steps between them and each row's guardrails. The rows'
answers and scores are in
`docs/results/test-qwen3-1.7b-{dpo,ctl}-s<seed>-2026-12-27`.

`analysis.json` counts where those answers went: how often each row asks for
clarification, how the outcomes moved from one arm to another, and which
status the training pairs prefer. It was written after the result was known,
so it is post hoc and decides nothing.

`sampling-1` is the first sampling, of 2026-12-25. It holds a folder per seed
and `readings.json`: the pair counts, the tables of how many of a prompt's
eight answers pass, and the GRPO gate, which asks on what share of the prompts
some of the eight pass and others fail. In each seed's folder:

- `samples.jsonl.gz`: eight answers to each of the 2,369 prompts, with labels.
- `greedy.jsonl.gz`: one greedy answer to each, with labels.
- `self_check.jsonl`: the 40 dev answers the run gave first, beside the served
  ones.
- `pairs.jsonl.gz`: the pairs, a right and a wrong answer to one prompt.
- `manifest.json`: the sampler's record of the run and the files' digests.

`sampling-2` is the registered fallback, of 2026-12-26, which ran because no
seed had the 100 pairs it needs: sixteen answers to each of the 749 prompts
that pairs come from, at temperature 1.0 instead of 0.8. Its folders hold the
same files but no `greedy.jsonl.gz`, and its `readings.json` has the pair
counts but no tables and no gate, since those read the first sampling alone.
The preference adapters are trained on these pairs. Nothing trains on
`sampling-1`'s.

`training` holds the records of the six training runs of 2026-12-27, one
folder per run: `dpo-v1-s<seed>` is DPO on a seed's pairs, and
`ctl-v1-s<seed>` its control, continued SFT on the same pairs' chosen answers.
In each folder:

- `run_manifest.json`: the recipe, seed, pairs, steps, libraries, image and
  scripts of the run, and the digests of its start adapter and of the adapter
  it trained.
- `log.jsonl`: the trainer's log, at the first step and then every fifth, with
  DPO's rewards.
- `out_of_memory.jsonl`, where a run halved its pairs per device: the error of
  each attempt that ran out of memory.

Beside the folders, `adapters.sha256` lists the digests of each trained
adapter's weights and config, and `unchanged.json` counts the entries of each
adapter that still hold the value its SFT start holds, the A and the B matrices
apart. The adapters themselves are not committed.

`scripts/pool_labels.py` wrote the labels, `scripts/preference_readings.py`
the pairs and the readings, `scripts/preference_runs.py` published the runs'
records, and `scripts/preference_ladder.py` and
`scripts/preference_analysis.py` wrote the two files of the result. CI runs all
five with `--check`.
