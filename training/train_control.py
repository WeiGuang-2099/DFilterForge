"""Continued SFT from one seed's SFT adapter on its pairs' chosen answers.

The control of the preference stage (``docs/decisions/preference-stage.md``,
Training). It has ``train_dpo.py``'s start, pairs, batch, steps and schedule,
and SFT's loss and learning rate: cross-entropy on the chosen answer's
tokens. It sees no rejected answer and no reference, so the difference
between the two arms is what the verifier's labels add.

    python training/train_control.py --seed 17 --adapter A --output-dir D

LoRA dropout is zeroed here with the function TRL's DPOTrainer zeroes it
with in the other arm. The run stops as a pipeline defect, exit 3, unless
every pair's prompt is the one the sampler read and SFT's ``check_prepared``
finds every row whole. ``preference_run.py`` has the rest: the stop on a
value that is not finite, the out-of-memory rule, the run directory and the
manifest. ``--cpu-smoke`` runs the same path on CPU.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from datasets import Dataset
import preference_run
import train_sft
from trl import SFTConfig
from trl import SFTTrainer
from trl.trainer.utils import disable_dropout_in_model

# SFT's recipe, learning rate included, with dropout off. SFT's length limit
# of None is named, as the other arm names it.
RECIPE: dict[str, Any] = {
    **train_sft.RECIPE,
    "lora_dropout": 0.0,
    "loss": "cross_entropy",
    "max_length": None,
}


def control_config(
    recipe: dict[str, Any], seed: int, output: Path, smoke: bool
) -> SFTConfig:
    """SFT's own config, with a loss that is not finite logged as it is.

    By default such a loss is left out of the logged mean, and the
    registered stop would never see it. The length limit is the recipe's.
    """
    config = train_sft.sft_config(recipe, seed, output, smoke)
    config.logging_nan_inf_filter = False
    config.max_length = recipe["max_length"]
    return config


def make_trainer(
    ready: preference_run.Ready, seed: int, output: Path
) -> SFTTrainer:
    """SFT's trainer over each pair's prompt and chosen answer, checked.

    Raises:
        preference_run.Defect: If TRL dropped a row or did not keep one
            whole.
    """
    disable_dropout_in_model(ready.model)
    rows = [
        {
            "input_ids": row["prompt_ids"] + row["chosen_ids"],
            "completion_mask": (
                [0] * len(row["prompt_ids"]) + [1] * len(row["chosen_ids"])
            ),
        }
        for row in ready.encoded
    ]
    trainer = SFTTrainer(
        model=ready.model,
        args=control_config(ready.recipe, seed, output, ready.smoke),
        train_dataset=Dataset.from_list(rows),
        processing_class=ready.tokenizer,
        callbacks=[preference_run.Guard(reference=False)],
    )
    try:
        train_sft.check_prepared(trainer, rows)
    except SystemExit as stop:
        raise preference_run.Defect(str(stop)) from None
    return trainer


def train(args: argparse.Namespace) -> dict[str, Any]:
    """Trains one attempt and returns its run manifest.

    Raises:
        preference_run.Stop: At a registered check.
    """
    ready = preference_run.prepare(args, RECIPE)
    trainer = make_trainer(ready, args.seed, args.output_dir)
    result = trainer.train()
    return preference_run.finish(
        "control", __file__, args, ready, trainer, result
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Runs the command line; returns the exit status."""
    description = (__doc__ or "").splitlines()[0]
    return preference_run.main(__file__, description, train, argv)


if __name__ == "__main__":
    raise SystemExit(main())
