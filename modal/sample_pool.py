"""Draw the preference stage's samples on Modal with training/sample_pool.py.

From the repository root, one seed at a time, the first so that it fills the
weight cache the others read:

    modal run --detach modal/sample_pool.py --seed 17

It runs on the stack modal/serve_vllm.py serves on, without its server, and
writes one directory per seed and sampling to the adapters volume. Copy one
into the ignored artifacts/ tree with the two lines below; `modal volume get`
needs the local directory to exist.

    New-Item -ItemType Directory -Force artifacts/sampling | Out-Null
    modal volume get dfilterforge-adapters sampling-1-s17 artifacts/sampling

--fallback draws the registered second sampling, 16 answers to each prompt of
the paired pool at temperature 1.0. It is run only if a seed has fewer than
100 pairs (docs/decisions/preference-stage.md, Pairs).

Modal starts a preempted function again on the same input; the script then
removes the partial output and begins again.
"""

from __future__ import annotations

import os
import subprocess
import sys

import modal

# modal/serve_vllm.py's stack, volumes and adapter layout.
GPU = "L4"
VLLM_VERSION = "0.21.0"
HF_CACHE_VOLUME = "dfilterforge-hf-cache"
VLLM_CACHE_VOLUME = "dfilterforge-vllm-cache"
ADAPTER_VOLUME = "dfilterforge-adapters"
CACHE_ROOT = "/cache"
ADAPTER_ROOT = "/adapters"
SEEDS = (17, 42, 2026)
# A run that is stopped keeps nothing, and no batched pace was ever measured
# on this stack: far more than the hour a seed should take.
TIMEOUT_SECONDS = 6 * 60 * 60
# The script reads its inputs from its parent's parent, so the files keep
# their repository paths under REMOTE_ROOT.
REMOTE_ROOT = "/root/dfilterforge"
FILES = (
    "training/sample_pool.py",
    "data/train/sampling/prompts.jsonl.gz",
    "data/train/sampling/manifest.json",
    "docs/results/sft-v1/adapters.sha256",
    "docs/results/dev-qwen3-1.7b-2026-10-07/prepared/C4.json",
    *(
        f"docs/results/dev-qwen3-1.7b-sft-s{seed}-2026-10-07/completions/C4.json"
        for seed in SEEDS
    ),
)
PACKAGE = "src/dfilterforge"


def output_name(seed: int, fallback: bool) -> str:
    """The directory one seed's sampling writes on the adapters volume."""
    return f"sampling-{2 if fallback else 1}-s{seed}"


def sample_command(seed: int, fallback: bool) -> list[str]:
    """The sampling script's argv for one seed."""
    return [
        *(sys.executable, f"{REMOTE_ROOT}/training/sample_pool.py"),
        *("--seed", str(seed)),
        *("--adapter", f"{ADAPTER_ROOT}/sft-v1-s{seed}/adapter"),
        *("--output-dir", f"{ADAPTER_ROOT}/{output_name(seed, fallback)}"),
        *(["--fallback"] if fallback else []),
    ]


# Up to its env, the server's image layer for layer, so that Modal can reuse
# what it built for the served rows.
image = (
    modal.Image.from_registry(
        "nvidia/cuda:12.9.0-devel-ubuntu22.04", add_python="3.12"
    )
    .entrypoint([])
    .uv_pip_install(f"vllm=={VLLM_VERSION}")
    .env({"HF_HOME": f"{CACHE_ROOT}/hf", "HF_XET_HIGH_PERFORMANCE": "1"})
    .add_local_dir(PACKAGE, f"{REMOTE_ROOT}/{PACKAGE}")
)
for path in FILES:
    image = image.add_local_file(path, f"{REMOTE_ROOT}/{path}")
adapters = modal.Volume.from_name(ADAPTER_VOLUME, create_if_missing=True)
app = modal.App("dfilterforge-sampling")


@app.function(
    image=image,
    gpu=GPU,
    volumes={
        CACHE_ROOT: modal.Volume.from_name(
            HF_CACHE_VOLUME, create_if_missing=True
        ),
        "/root/.cache/vllm": modal.Volume.from_name(
            VLLM_CACHE_VOLUME, create_if_missing=True
        ),
        ADAPTER_ROOT: adapters,
    },
    timeout=TIMEOUT_SECONDS,
)
def sample(seed: int, fallback: bool) -> None:
    """Samples one seed and commits what the script wrote.

    A failed self-check exits 3 with its answers written; they are kept, and
    the function then fails so that the session stops there.
    """
    # Set here, not in the image: Modal has a PYTHONPATH of its own. The
    # engine's process, which loads the script again, inherits it.
    package = {"PYTHONPATH": f"{REMOTE_ROOT}/src"}
    code = subprocess.run(
        sample_command(seed, fallback), check=False, env=os.environ | package
    )
    adapters.commit()
    code.check_returncode()


@app.local_entrypoint()
def main(seed: int, fallback: bool = False) -> None:
    """Runs sample remotely; the script refuses a seed it does not list."""
    sample.remote(seed, fallback)
