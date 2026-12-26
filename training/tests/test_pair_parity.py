"""Each preference pair trains on the prompt its answers were sampled for.

training/sample_pool.py recorded, for every prompt, the digest of the token
ids its engine read, and a committed pair carries that digest. The first
test renders every pair's prompt as the two trainers do and holds its tokens
to that digest. The others hold what each trainer feeds, after TRL's own
tokenizing and collating, to the prompt, the answer and the stop token, and
show that another prompt or a length limit stops the run in either arm; TRL's
default limit would have stopped DPO's. As test_parity.py, they need the
pinned tokenizer, which the training image fetches at build time.
"""

import argparse
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# pylint: disable=wrong-import-position
import pair_rows
import preference_run
import train_control
import train_dpo
import train_sft

# pylint: enable=wrong-import-position

_THINKING_OFF = "<|im_start|>assistant\n<think>\n\n</think>\n\n"
# The registered minimum of pairs a seed trains on.
_ENOUGH = 100


def _ready(
    tmp_path: Path, seed: int, recipe: dict[str, object]
) -> preference_run.Ready:
    """The smoke's start and model, with every pair of the seed encoded."""
    args = argparse.Namespace(
        cpu_smoke=True,
        seed=seed,
        output_dir=tmp_path,
        adapter=None,
        rehearsal=False,
    )
    ready = preference_run.prepare(args, recipe)
    return ready._replace(
        encoded=[
            preference_run.encode(ready.tokenizer, row)
            for row in ready.pairs.rows
        ]
    )


def test_every_pair_renders_to_the_prompt_the_sampler_read():
    """The prompt's tokens are the sampler's; the answers are verbatim."""
    tokenizer = train_sft.load_tokenizer()
    stop = tokenizer.eos_token_id
    assert tokenizer.eos_token == train_sft.STOP
    for seed in pair_rows.SEEDS:
        rows = pair_rows.load(seed).rows
        assert len(rows) >= _ENOUGH
        assert len({row.id for row in rows}) == len(rows)
        for row in rows:
            served = tokenizer.apply_chat_template(
                row.messages,
                tokenize=False,
                add_generation_prompt=True,
                enable_thinking=False,
            )
            assert served.endswith(_THINKING_OFF)
            encoded = preference_run.encode(tokenizer, row)
            prompt = encoded["prompt_ids"]
            assert encoded["prompt"] == served
            assert prompt == tokenizer(served)["input_ids"]
            assert pair_rows.prompt_digest(prompt) == row.prompt_sha256
            assert row.chosen != row.rejected
            for answer, ids in (
                (row.chosen, encoded["chosen_ids"]),
                (row.rejected, encoded["rejected_ids"]),
            ):
                assert ids[-1] == stop and stop not in ids[:-1]
                assert (
                    prompt + ids
                    == tokenizer(
                        served + answer + train_sft.STOP,
                        add_special_tokens=False,
                    )["input_ids"]
                )
                assert tokenizer.decode(ids, skip_special_tokens=True) == answer


def test_a_prompt_the_sampler_did_not_read_stops_the_run():
    """A pair whose prompt renders to other tokens is a pipeline defect."""
    tokenizer = train_sft.load_tokenizer()
    row = pair_rows.load(17).rows[0]
    *before, last = row.messages
    other = [*before, {**last, "content": last["content"] + " "}]
    preference_run.encode(tokenizer, row)

    with pytest.raises(preference_run.Defect, match="not the one the sampler"):
        preference_run.encode(tokenizer, row._replace(messages=other))


@pytest.mark.parametrize("seed", pair_rows.SEEDS)
def test_both_trainers_feed_every_pair_whole(tmp_path: Path, seed: int):
    """Neither trainer drops or cuts a pair of the seed's.

    Each ``make_trainer`` runs its arm's check on every row and raises if
    TRL's prepared tokens are not the pairing's.
    """
    dpo = _ready(tmp_path, seed, train_dpo.RECIPE)
    control = _ready(tmp_path, seed, train_control.RECIPE)

    trainer = train_dpo.make_trainer(dpo, seed, tmp_path)
    train_control.make_trainer(control, seed, tmp_path)

    assert len(trainer.train_dataset) == len(dpo.pairs.rows) >= _ENOUGH
    assert [row["id"] for row in control.encoded] == [
        row["id"] for row in dpo.encoded
    ]


def test_a_length_limit_stops_the_dpo_run(tmp_path: Path):
    """TRL's default limit drops every pair; a longer one cuts them.

    Both end the run as a pipeline defect before its first step.
    """
    ready = _ready(tmp_path, 17, train_dpo.RECIPE)
    longest_prompt = max(len(row["prompt_ids"]) for row in ready.encoded)
    assert min(len(row["prompt_ids"]) for row in ready.encoded) > 1024

    with pytest.raises(preference_run.Defect, match="dropped"):
        train_dpo.make_trainer(
            ready._replace(recipe={**ready.recipe, "max_length": 1024}),
            17,
            tmp_path,
        )
    cut = _ready(tmp_path, 17, train_dpo.RECIPE)
    with pytest.raises(preference_run.Defect, match="not the pairing's"):
        train_dpo.make_trainer(
            cut._replace(
                recipe={**cut.recipe, "max_length": longest_prompt + 1}
            ),
            17,
            tmp_path,
        )


def test_a_length_limit_stops_the_control_run(tmp_path: Path):
    """A limit that drops the control's rows or cuts them ends its run too."""
    ready = _ready(tmp_path, 17, train_control.RECIPE)
    longest = max(
        len(row["prompt_ids"]) + len(row["chosen_ids"]) for row in ready.encoded
    )

    with pytest.raises(preference_run.Defect, match="dropped or added"):
        train_control.make_trainer(
            ready._replace(recipe={**ready.recipe, "max_length": 1024}),
            17,
            tmp_path,
        )
    cut = _ready(tmp_path, 17, train_control.RECIPE)
    with pytest.raises(preference_run.Defect, match="differs from"):
        train_control.make_trainer(
            cut._replace(recipe={**cut.recipe, "max_length": longest - 1}),
            17,
            tmp_path,
        )
