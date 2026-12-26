# Preference-stage samplings

The three SFT adapters' answers to training prompts, drawn for the
[preference stage](../../decisions/preference-stage.md). Every answer here
comes from vLLM's offline engine, a second inference path beside the server
that gave the published scores.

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
The preference adapters will be trained on these pairs; none is trained yet.
Nothing trains on `sampling-1`'s.

`scripts/pool_labels.py` wrote the labels and `scripts/preference_readings.py`
the pairs and the readings. CI runs both with `--check`.
