"""Train one preference adapter on Modal: DPO or its control, for one seed.

From the repository root, one command per run, six in all:

    modal run --detach modal/train_preference.py --arm dpo --seed 17

It runs training/train_dpo.py or training/train_control.py unchanged, on
modal/train_sft.py's image and GPU type, from the seed's SFT adapter on the
adapters volume, and writes adapter/, log.jsonl and run_manifest.json to
dpo-v1-s<seed>/ or ctl-v1-s<seed>/ there. The six runs share this image, and
each manifest records its id. Copy a run into the ignored artifacts/ tree
with the two lines below; `modal volume get` needs the local directory to
exist.

    New-Item -ItemType Directory -Force artifacts/preference | Out-Null
    modal volume get dfilterforge-adapters dpo-v1-s17 artifacts/preference

Before the six, `--rehearsal` runs the same script for two optimizer steps,
to rehearsal/dpo-v1-s<seed>/ or rehearsal/ctl-v1-s<seed>/ on the volume,
where no run writes. A rehearsal is none of the six runs and starts over
each time.

A finished run is left alone. A run that a registered check or an error
ended leaves stopped.json and is not started again until its directory is
removed (`modal volume rm -r dfilterforge-adapters dpo-v1-s17`), which
docs/decisions/preference-stage.md (Training, Failures) allows only for a
pipeline defect it names a correction for. Modal starts a preempted function
again on the same input; the script then removes the partial output and
begins again.

Sources: as modal/train_sft.py's. MODAL_IMAGE_ID, which the scripts record,
is one of the variables Modal sets in every container
(modal.com/docs/guide/environment_variables, read 2026-12-26).
"""

from __future__ import annotations

import os
import subprocess
import sys

import modal

# modal/train_sft.py's GPU, volumes, adapter layout and image.
GPU = "L4"
SEEDS = (17, 42, 2026)
HF_CACHE_VOLUME = "dfilterforge-hf-cache"
ADAPTER_VOLUME = "dfilterforge-adapters"
CACHE_ROOT = "/cache"
ADAPTER_ROOT = "/adapters"
UV_VERSION = "0.9.28"
# A DPO run should take about 20 minutes; this leaves room for three
# attempts under the out-of-memory rule.
TIMEOUT_SECONDS = 2 * 60 * 60
# Each arm's script and the name its runs' directories start with.
SCRIPTS = {"dpo": "train_dpo.py", "control": "train_control.py"}
NAMES = {"dpo": "dpo-v1", "control": "ctl-v1"}
# The directory rehearsals write under, as training/preference_run.py asks.
REHEARSAL = "rehearsal"
# The scripts read their inputs from their parent's parent, so the files
# keep their repository paths under REMOTE_ROOT. Nothing else of the
# repository is in the image.
REMOTE_ROOT = "/root/dfilterforge"
FILES = (
    "training/train_sft.py",
    "training/pair_rows.py",
    "training/preference_run.py",
    "training/train_dpo.py",
    "training/train_control.py",
    "data/train/sampling/prompts.jsonl.gz",
    "data/train/sampling/manifest.json",
    "docs/results/sft-v1/adapters.sha256",
    *(
        f"docs/results/preference/sampling-2/s{seed}/pairs.jsonl.gz"
        for seed in SEEDS
    ),
)


def output_dir(arm: str, seed: int, rehearsal: bool = False) -> str:
    """Where one run's adapter, log and run manifest are written.

    A rehearsal's go under a directory of their own, where no run writes.
    """
    name = f"{NAMES[arm]}-s{seed}"
    if rehearsal:
        return f"{ADAPTER_ROOT}/{REHEARSAL}/{name}"
    return f"{ADAPTER_ROOT}/{name}"


def train_command(arm: str, seed: int, rehearsal: bool = False) -> list[str]:
    """The unchanged training script's argv for one arm and seed."""
    return [
        *(sys.executable, f"{REMOTE_ROOT}/training/{SCRIPTS[arm]}"),
        *("--seed", str(seed)),
        *("--adapter", f"{ADAPTER_ROOT}/sft-v1-s{seed}/adapter"),
        *("--output-dir", output_dir(arm, seed, rehearsal)),
        *(("--rehearsal",) if rehearsal else ()),
    ]


image = (
    modal.Image.debian_slim(python_version="3.12")
    .uv_sync("training", extras=["cu126"], uv_version=UV_VERSION)
    .env({"HF_HOME": f"{CACHE_ROOT}/hf", "HF_XET_HIGH_PERFORMANCE": "1"})
)
for path in FILES:
    image = image.add_local_file(path, f"{REMOTE_ROOT}/{path}")
adapters = modal.Volume.from_name(ADAPTER_VOLUME, create_if_missing=True)
app = modal.App("dfilterforge-preference")


@app.function(
    image=image,
    gpu=GPU,
    volumes={
        CACHE_ROOT: modal.Volume.from_name(
            HF_CACHE_VOLUME, create_if_missing=True
        ),
        ADAPTER_ROOT: adapters,
    },
    timeout=TIMEOUT_SECONDS,
)
def train(arm: str, seed: int, rehearsal: bool = False) -> None:
    """Trains one adapter and commits what the script wrote.

    A stopped run exits with its record written. The record is kept, and the
    function then fails so that the session stops there.
    """
    # Unbuffered, so that each logged step shows while the run is live: the
    # trainer prints them without flushing, to a pipe.
    live = {"PYTHONUNBUFFERED": "1"}
    done = subprocess.run(
        train_command(arm, seed, rehearsal),
        check=False,
        env=os.environ | live,
    )
    adapters.commit()
    done.check_returncode()


@app.local_entrypoint()
def main(arm: str, seed: int, rehearsal: bool = False) -> None:
    """Runs train remotely; the script refuses a seed it does not list."""
    if arm not in SCRIPTS:
        raise SystemExit(f"--arm is one of {', '.join(SCRIPTS)}")
    train.remote(arm, seed, rehearsal)
