"""DPO from one seed's SFT adapter on that seed's preference pairs.

One run per seed on a CUDA host, in the cu126 environment (README.md), with
the seed's SFT adapter as --adapter and a new directory as --output-dir:

    python training/train_dpo.py --seed 17 --adapter A --output-dir D

``docs/decisions/preference-stage.md`` (Training) registers the recipe:
TRL's DPOTrainer with the sigmoid loss, beta 0.1 and learning rate 5e-5, and
SFT's recipe for every other field. The start adapter goes in as a PeftModel
with no ``peft_config``, so TRL copies it into a frozen adapter named ``ref``
and scores the reference with that copy: the reference is the SFT adapter.
``ref`` is deleted before the trained adapter is saved.

The run stops as a pipeline defect, exit 3, unless every pair's prompt is
the one the sampler read, TRL feeds every pair whole (its default
``max_length`` of 1,024 tokens would drop all of them) and the first logged
rewards are 0. ``preference_run.py`` has the rest: the stop on a value that
is not finite, the out-of-memory rule, the run directory and the manifest.
``--cpu-smoke`` runs the same path on CPU with a tiny random Qwen3 and an
adapter made for it.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from datasets import Dataset
import preference_run
import train_sft
from trl import DPOConfig
from trl import DPOTrainer

# SFT's recipe with the fields the registered table changes. Dropout is off
# because TRL's disable_dropout zeroes every dropout module, LoRA's included.
RECIPE: dict[str, Any] = {
    **train_sft.RECIPE,
    "lora_dropout": 0.0,
    "learning_rate": 5e-5,
    "loss": "sigmoid",
    "beta": 0.1,
    "max_length": None,
}
# The adapter TRL adds as a frozen copy of the one it trains.
REFERENCE = "ref"


def dpo_config(
    recipe: dict[str, Any], seed: int, output: Path, smoke: bool
) -> DPOConfig:
    """Maps the recipe onto TRL's config; pairs are never truncated."""
    return DPOConfig(
        output_dir=str(output),
        seed=seed,
        data_seed=seed,
        num_train_epochs=recipe["epochs"],
        max_steps=recipe["max_steps"],
        per_device_train_batch_size=recipe["batch_size"],
        gradient_accumulation_steps=recipe["gradient_accumulation"],
        learning_rate=recipe["learning_rate"],
        lr_scheduler_type=recipe["lr_scheduler"],
        warmup_steps=recipe["warmup"],
        max_grad_norm=recipe["max_grad_norm"],
        weight_decay=0.0,
        optim=recipe["optim"],
        logging_steps=recipe["logging_steps"],
        logging_first_step=True,
        save_strategy="no",
        report_to="none",
        disable_tqdm=True,
        bf16=not smoke,
        use_cpu=smoke,
        gradient_checkpointing=not smoke,
        max_length=recipe["max_length"],
        dataloader_num_workers=0,
        # By default a loss that is not finite is left out of the logged
        # mean, and the registered stop would never see it.
        logging_nan_inf_filter=False,
        loss_type=[recipe["loss"]],
        beta=recipe["beta"],
        disable_dropout=True,
    )


def check_prepared(
    trainer: DPOTrainer, encoded: Sequence[dict[str, Any]]
) -> None:
    """Stops unless TRL kept every pair and feeds both its sides whole.

    TRL tokenizes the text itself, drops a pair whose prompt reaches
    ``max_length`` when it prepares the dataset, and cuts the others there in
    its collator. So each prepared pair goes through that collator alone, and
    what comes out is compared with the pairing's tokens.

    Raises:
        preference_run.Defect: If a pair is missing, or a sequence or its
            answer mask differs from the pairing's.
    """
    prepared = trainer.train_dataset
    if prepared is None or len(prepared) != len(encoded):
        raise preference_run.Defect("the trainer dropped or added pairs")
    for row, ready in zip(encoded, prepared, strict=True):
        batch = trainer.data_collator([ready])
        prompt = row["prompt_ids"]
        for side, answer in enumerate((row["chosen_ids"], row["rejected_ids"])):
            kept = batch["attention_mask"][side].bool()
            tokens = batch["input_ids"][side][kept].tolist()
            mask = batch["completion_mask"][side][kept].tolist()
            if tokens != prompt + answer or mask != (
                [0] * len(prompt) + [1] * len(answer)
            ):
                raise preference_run.Defect(
                    f"{row['id']}: the trainer's tokens are not the pairing's"
                )


def make_trainer(
    ready: preference_run.Ready, seed: int, output: Path
) -> DPOTrainer:
    """TRL's trainer over the pairs as text, checked before any step.

    Raises:
        preference_run.Defect: If TRL made no copy of the start adapter, or
            did not keep every pair whole.
    """
    trainer = DPOTrainer(
        model=ready.model,
        args=dpo_config(ready.recipe, seed, output, ready.smoke),
        train_dataset=Dataset.from_list(
            [
                {key: row[key] for key in ("prompt", "chosen", "rejected")}
                for row in ready.encoded
            ]
        ),
        processing_class=ready.tokenizer,
        callbacks=[preference_run.Guard(reference=True)],
    )
    if REFERENCE not in trainer.model.peft_config:
        raise preference_run.Defect("TRL made no copy of the start adapter")
    check_prepared(trainer, ready.encoded)
    return trainer


def train(args: argparse.Namespace) -> dict[str, Any]:
    """Trains one attempt and returns its run manifest.

    Raises:
        preference_run.Stop: At a registered check.
    """
    ready = preference_run.prepare(args, RECIPE)
    trainer = make_trainer(ready, args.seed, args.output_dir)
    result = trainer.train()
    # The saved adapter is the trained one alone.
    trainer.model.delete_adapter(REFERENCE)
    return preference_run.finish("dpo", __file__, args, ready, trainer, result)


def main(argv: Sequence[str] | None = None) -> int:
    """Runs the command line; returns the exit status."""
    description = (__doc__ or "").splitlines()[0]
    return preference_run.main(__file__, description, train, argv)


if __name__ == "__main__":
    raise SystemExit(main())
