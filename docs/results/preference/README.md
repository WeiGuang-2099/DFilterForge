# Preference-stage samplings

The three SFT adapters' answers to training prompts, drawn for the
[preference stage](../../decisions/preference-stage.md). Every answer here
comes from vLLM's offline engine, a second inference path beside the server
that gave the published scores.

`sampling-1` is the first sampling, of 2026-12-25. It holds `readings.json`,
the pair counts, the GRPO gate and the tables, and a folder per seed:

- `samples.jsonl.gz`: eight answers to each of the 2,369 prompts, with labels.
- `greedy.jsonl.gz`: one greedy answer to each, with labels.
- `self_check.jsonl`: the 40 dev answers the run gave first, beside the served
  ones.
- `pairs.jsonl.gz`: the pairs, a right and a wrong answer to one prompt.
- `manifest.json`: the sampler's record of the run and the files' digests.

`scripts/pool_labels.py` wrote the labels and `scripts/preference_readings.py`
the pairs and the readings. CI runs both with `--check`.
