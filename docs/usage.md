# Usage

Run every command from the repository root; Docker must be in Linux container
mode; in Git Bash prefix Docker commands with `MSYS_NO_PATHCONV=1`.

## Development

The reproducible entry point is Docker Compose:

```text
docker compose --profile pilot run --rm lab doctor
docker compose --profile dev build test
docker compose --profile dev run --rm test
SOURCE_COMMIT=$(git rev-parse HEAD) docker compose --profile web-local up --build
```

The last command serves the site at `http://127.0.0.1:3000/DFilterForge/`;
page links name `SOURCE_COMMIT`, so the build refuses to run without it.

The Docker daemon must be running in Linux container mode. tshark execution,
the catalog freeze and scoring all run in containers. Split generation, field
retrieval and prompt preparation are pure Python and also run on the host with
`uv run --frozen`. The hosted model call must run on the host, because the
lab, test and dev containers all run with `network_mode: none`.

The `Dockerfile` verifies the official Wireshark 4.6.8 source archive against
its published SHA-256 before building a tshark-only runtime. The CLI container
runs without a network, Linux capabilities, or root privileges.

tshark is compiled from a fixed Ubuntu image digest and the Ubuntu archive's
snapshot of 2026-12-10 (`TSHARK_BUILD_IMAGE` and `TSHARK_BUILD_SNAPSHOT` in
the `Dockerfile`). Leave both alone. Every committed receipt records the
binary's hash, and Ubuntu's compiler and linker updates of December 2026
compile another binary from the same source, which `score --check` then
refuses for every committed run.

## Three local execution cases

Generate nine deterministic captures using seeds 17, 42, and 2026:

```text
docker compose --profile pilot build lab
docker compose --profile pilot run --rm lab fixtures generate --output-dir /workspace/artifacts/pilot
```

The generated task IDs are `tcp-syn-no-ack`, `dns-udp-query`, and
`udp-destination-53`. Each has independent packet labels and a near-wrong
filter witness. Run a case with the source revision you are evaluating:

```text
docker compose --profile pilot run --rm lab evaluate-live --spec /workspace/artifacts/pilot/specs/tcp-syn-no-ack.json --candidate-ir /workspace/artifacts/pilot/intents/tcp-syn-no-ack.json --capture-root /workspace/artifacts/pilot/captures --run-id syn-example --created-at 2026-09-04T00:00:00Z --code-revision YOUR_REVISION --output /workspace/artifacts/pilot/syn.receipt.json
docker compose --profile pilot run --rm lab replay-run --receipt /workspace/artifacts/pilot/syn.receipt.json --spec /workspace/artifacts/pilot/specs/tcp-syn-no-ack.json --candidate-ir /workspace/artifacts/pilot/intents/tcp-syn-no-ack.json --capture-root /workspace/artifacts/pilot/captures
```

Replace the task ID to run the DNS and UDP cases. `evaluate-live` executes
both reference and candidate filters and rejects a reference that disagrees
with the independent labels. Candidate differences remain visible in the
receipt. Its environment sidecar records measured binary and runner identity;
it explicitly lists unmeasured container and shared-library properties.
The summary includes a packet-set hash that excludes runtime measurements.
For a packet diff, the trace sidecar records actual tshark matches for every
candidate and canonical leaf predicate on counterexample frames. It does not
record packet payloads or inferred field values. `replay-run` requires the
specification, the curated capture root, and either the candidate IR or
`--receipt-filter`, which replays the receipt's own display filter. It
re-executes the reference and the candidate, plus any needed predicate filters
when given an IR. Its replay decision uses exact frame tuples and ignores
runtime and stored hash claims.

The runner snapshots at most 16 MiB per capture, allows at most five seconds
per tshark process, limits output and frame count, and kills the process group
on completion or failure. Display filters are passed as a single argument with
`shell=False`. These limits complement the container resource restrictions.

## Frozen field catalog

The Docker build freezes the complete tshark field and value inventory in
`/opt/dfilterforge/catalog.sqlite3`, including the actual version and isolated
dissector configuration. SQLite is part of Python's standard library. The
compiler reads the fields referenced by an intent from that inventory, keeping
memory bounded without restricting validation to a protocol whitelist.

`compile` and `evaluate-live` validate fields, operators, literal types, and the
catalog's runtime binding before any capture execution. A supplied catalog is
checked against the frozen environment. The domain compiler remains independent
of file storage and subprocess execution.

```text
docker compose --profile pilot run --rm lab catalog freeze --output /workspace/artifacts/catalog.sqlite3
docker compose --profile pilot run --rm lab compile --intent-ir /workspace/artifacts/pilot/intents/tcp-syn-no-ack.json
```

The SQLite catalog is generated inside the pinned image. Rebuilding and
extracting twice in the same environment must produce identical catalog bytes;
this checks reproducibility without adding repeated whole-file work to
compilation.

## Semantic benchmark

The pilot suite contains 36 authored specifications with an independent
semantic review, each with three probes and a near-wrong filter. Packet labels
come from named synthetic packet recipes independently of the IR and
display-filter strings. The suite includes explicit counterexamples for field
absence, direction, Boolean flags, numeric boundaries, DNS, subnets, and nested
logic. Generated manifests record `ready` status, `reviewed` review status, and
the review provenance. These are curated pilot fixtures, not a held-out model
test set.

```text
docker compose --profile dev run --rm --volume "${PWD}/artifacts:/workspace/artifacts" test python scripts/benchmark_gate.py --phase suite --source-revision YOUR_REVISION --output-dir /workspace/artifacts/benchmark
docker compose --profile dev run --rm --volume "${PWD}/artifacts:/workspace/artifacts" test python scripts/benchmark_gate.py --phase stability --source-revision YOUR_REVISION --output-dir /workspace/artifacts/benchmark
```

The stability phase executes all 50 byte-distinct captures against all 150
different filter strings twice (15,000 tshark calls). It compares exact frame
tuples and writes progress after each capture. The extra boundary filters are
runtime stress inputs, not additional authored specifications. Different filter
strings do not imply different semantics.

An interrupted stability run can resume from a matching local checkpoint. Use
`--restart-stability` to discard an existing checkpoint explicitly.

CI runs the semantic oracle and mutation checks. The longer complete stability
matrix is an explicit release measurement. Passing these synthetic gates does
not measure model compile validity or silent-wrong rate.

## Hosted model run

`RUN` below is `dev-qwen3-32b-v2-2026-09-23`: qwen/qwen3-32b on the dev split
via deepinfra, fallbacks off, with the second typed-IR prompt; the date records
when its prompts were frozen (UTC). Its C1 and C2 prompts are byte-identical to
the first run's, `dev-qwen3-32b-2026-09-21`, which is scored and committed.
The [protocol](protocol.md) defines what is measured.

1. Build the test image the prompts are prepared in.
2. Prepare the prompts. Done for `RUN`: `publish` refuses a new `prepare.json`,
   so restore a lost `artifacts/model-eval/RUN` by copying
   `docs/results/RUN/prepare.json` and `prepared/` into it instead.
3. Set `DFILTERFORGE_MODEL_API_KEY` in your shell only. It is never written to
   a file, and `publish` refuses any file holding it or a token-shaped string.
4. Save the third line below as `artifacts/call-config.json` (ignored) with
   the provider's prices filled in; prices cannot be added after the run.
5. Call on the host. On exit 1, read the printed `stop_reason`. `null`:
   items met HTTP 429 and are pending; re-run with `--resume`.
   `transient_failure`: the pass stopped at its first HTTP 5xx or 408,
   timeout or dropped connection, which used one attempt of that one item;
   wait, then re-run with `--resume`. `fatal_http`: fix the key or credit,
   then resume. `budget`: the 0.25 USD cap cannot cover the next request;
   the run cannot be published.
   `thinking_not_honoured` (`--gate-first`, on by default) ends the run: move
   `artifacts/model-eval/RUN/runs/RUN` out of `runs/`, change the provider or
   model (a new model needs a new `RUN`) and call again without `--resume`.
6. Publish the run beside the frozen prompts.
7. Score offline in the lab container, then commit `docs/results/RUN`.

```text
docker compose --profile dev build test
docker compose --profile dev run --rm --volume "${PWD}/artifacts:/workspace/artifacts" test python scripts/model_run.py prepare --catalog /opt/dfilterforge/catalog.sqlite3 --output-dir /workspace/artifacts/model-eval/RUN --source-revision YOUR_REVISION
{"endpoint_url": "https://openrouter.ai/api/v1/chat/completions", "settings": {"model_id": "qwen/qwen3-32b", "openrouter": {"provider_order": ["deepinfra"], "allow_fallbacks": false, "reasoning": "enabled_false"}}, "prices": {"usd_per_million_input": INPUT_PRICE, "usd_per_million_output": OUTPUT_PRICE, "source": "PRICE_SOURCE"}}
uv run --frozen python scripts/model_run.py call --prepare-dir artifacts/model-eval/RUN --run-id RUN --config artifacts/call-config.json --max-usd 0.25 --source-revision YOUR_REVISION
uv run --frozen python scripts/model_run.py publish --run-dir artifacts/model-eval/RUN/runs/RUN --output docs/results/RUN
docker compose --profile pilot build lab
docker compose --profile pilot run --rm lab score --run-dir /workspace/results/RUN --code-revision YOUR_REVISION
```

Step 5 is the only command here that needs a key and spends money; every other
command is exercised by the test suite or by CI. The
[reference](results/dev-qwen3-32b-v2-2026-09-23/control-reference/summary.md)
and [mutation](results/dev-qwen3-32b-v2-2026-09-23/control-mutation/summary.md)
control scores are the scorer's measured baseline; the model's numbers are in
`docs/results/RUN/scored/summary.md`, where C2 and C4 also print how often
retrieval listed every gold field. `--check` (plus `--control reference`
or `mutation`) reproduces any of them without a key.

## List arms

The [list-arms note](decisions/list-arms.md) registers these runs: `SET`
below is one of its prompt sets, `RUN` a run id, `CONFIG` and `CAP` that
model's config and the run's cap. The entries of the full lists and the five
prompt sets are written in the test image, with no key:

```powershell
docker compose --profile dev run --rm --volume "${PWD}/data:/workspace/data" test python scripts/full_list_data.py
docker compose --profile dev run --rm --volume "${PWD}/artifacts:/workspace/artifacts" test python scripts/model_run.py prepare --split test --output-dir /workspace/artifacts/model-eval/test-qwen3-32b-frozen-2026-12-28 --source-revision YOUR_REVISION
docker compose --profile dev run --rm --volume "${PWD}/artifacts:/workspace/artifacts" test python scripts/model_run.py prepare --split test --conditions C2 C4 --list-arm open --output-dir /workspace/artifacts/model-eval/test-qwen3-32b-open-2026-12-28 --source-revision YOUR_REVISION
docker compose --profile dev run --rm --volume "${PWD}/artifacts:/workspace/artifacts" test python scripts/model_run.py prepare --split test --conditions C2 C4 --list-arm full --output-dir /workspace/artifacts/model-eval/test-qwen3-32b-full-2026-12-28 --source-revision YOUR_REVISION
```

The two dev sets are made like the last two, with `--split dev`. All five
are committed under `docs/results`, and a lost copy in `artifacts/model-eval`
is restored from there. With the key in the shell, each run is one call
(paid), sent again with `--resume` after a `transient_failure` or while items
are pending; the note gives the order and the stop rules. Send every run
from this one folder: a run id that is also sent from another folder is paid
twice.

```powershell
uv run --frozen python scripts/model_run.py call --prepare-dir artifacts/model-eval/SET --run-id RUN --config docs/decisions/evidence/bakeoff/configs/CONFIG.json --max-usd CAP --source-revision (git rev-parse --short HEAD) --gate-first --max-attempts 3 --min-interval-seconds 1.0
```

Publish and score each complete run that is no outage under the note's rule
4, as under Hosted model run. In the place of an outage publish its re-run,
and copy the outage's `run_manifest.json` to
`docs/results/list-arms/first-try-RUN.json`. A test run that is not run gets
its reason in `docs/results/list-arms/not-run.json`, a JSON object from run
id to reason. Then write the readings to `docs/results/list-arms/` and check
them as CI does:

```powershell
uv run --frozen python scripts/list_reading.py
uv run --frozen python scripts/list_reading.py --check
```

## Self-served runs on Modal

Qwen/Qwen3-1.7B and its SFT adapters are served and trained on Modal by
`modal/serve_vllm.py` and `modal/train_sft.py`; the [self-served
note](decisions/self-served-runs.md) holds the stack, the run ids and the
rules. Every command below runs in Windows PowerShell 5.1 at the root of the
owner's checkout, on `main` once this lands. Commands marked paid start a
GPU; nothing else spends money.

Estimates, not measurements: an L4 container costs about USD 1/h (USD 0.80
for the GPU, the rest CPU and memory); a request takes about 5 s (the hosted
runs averaged about 800 prompt and 130 to 260 answer tokens, an L4 decodes
this model at roughly 70 to 90 tokens per second, and the call paces at 1 s);
a server start takes 2 to 5 minutes and the server idles 5 minutes before it
scales to zero.

| Step | GPU time | USD |
| --- | ---: | ---: |
| Deploy (image build, CPU only) | none | under 0.05 |
| One dev pass, 160 requests, with start and idle | about 20 min | about 0.30 |
| One test pass, 448 requests, with idle | about 45 min | about 0.75 |
| Train one seed, 3 epochs over 1,299 rows | about 1 h | about 1.00 |
| Whole plan: four rows on dev and test, three seeds trained | about 7 h | about 7 |

### Once

1. Install the Modal client and log in. Set the workspace's usage limit to
   USD 20 a month on https://modal.com/settings/usage (Usage and Billing),
   on total usage with the monthly credit included (owner ruling of
   2026-12-10, before the preference stage); the Starter plan's USD 30
   monthly credit covers the whole plan.
2. Make the server's key: create a Proxy Auth Token on
   https://modal.com/settings/proxy-auth-tokens and keep its ID (`wk-...`)
   and secret (`ws-...`, shown only once) in your password manager. The key
   the call step sends is the two joined by a period,
   `wk-<id>.ws-<secret>`. Modal's proxy answers every request without it
   with 401 before a container starts, so nobody else can start the GPU.
3. Deploy, fill in the call config with the URL the deploy prints
   (`https://<workspace>--dfilterforge-vllm-server.us-east.modal.direct`):
   replace `WORKSPACE` in `$url` below with your part of it, then stop the
   app. Each session deploys it again and stops it at the end.
4. Copy the committed prompt sets to where the call step reads them.

```powershell
uv tool install modal==1.6.1
modal setup
modal deploy modal/serve_vllm.py
$url = "https://WORKSPACE--dfilterforge-vllm-server.us-east.modal.direct"
New-Item -ItemType Directory -Force artifacts/modal | Out-Null
(Get-Content modal/call-config.json -Raw).Replace("https://WORKSPACE--dfilterforge-vllm-server.us-east.modal.direct", $url) | Set-Content -Encoding ascii -NoNewline artifacts/modal/qwen3-1.7b.json
foreach ($id in "dev-qwen3-1.7b-2026-10-07", "test-qwen3-1.7b-2026-10-07") { New-Item -ItemType Directory -Force "artifacts/model-eval/$id" | Out-Null; Copy-Item "docs/results/$id/prepare.json", "docs/results/$id/prepared" "artifacts/model-eval/$id" -Recurse -Force }
modal app stop -y dfilterforge-vllm
```

The deploy builds the image once and starts no GPU until a request with
the key arrives. The last line is required: no app stays deployed between
sessions. Without `-y`, `modal app stop` asks to confirm and Enter
answers no.

### Each session

First set `$url` and write the call config from it, so the calls and
the wait below reach the same host. Then, without the key in the shell,
run each call you will send this session: it must stop at
`api_key_missing` (exit 2), which proves that the cap, prompts, source
digests, freeze admission and config pass the call step's own checks; the
call step has no `--dry-run`. It checks the key before the run directory,
so it does not show whether a fresh call would find the run already
started: use `--resume` only for a run an earlier session left pending.
Go on only if every call stopped there. Then deploy, read the key, wake
the server (paid: it starts the GPU) and
wait until `/v1/models` lists the served names. The first start downloads
the weights (about 4 GB).

```powershell
$env:PYTHONIOENCODING = "utf-8"
$url = "https://WORKSPACE--dfilterforge-vllm-server.us-east.modal.direct"
(Get-Content modal/call-config.json -Raw).Replace("https://WORKSPACE--dfilterforge-vllm-server.us-east.modal.direct", $url) | Set-Content -Encoding ascii -NoNewline artifacts/modal/qwen3-1.7b.json
uv run --frozen python scripts/model_run.py call --prepare-dir artifacts/model-eval/dev-qwen3-1.7b-2026-10-07 --run-id dev-qwen3-1.7b-2026-10-07 --config artifacts/modal/qwen3-1.7b.json --max-usd 0.05 --source-revision (git rev-parse --short HEAD) --gate-first --max-attempts 3 --min-interval-seconds 1.0
modal deploy modal/serve_vllm.py
$secure = Read-Host -AsSecureString "Proxy key wk-<id>.ws-<secret>"
$env:DFILTERFORGE_MODEL_API_KEY = [System.Net.NetworkCredential]::new("", $secure).Password
Remove-Variable secure
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$h = @{ Authorization = "Bearer $env:DFILTERFORGE_MODEL_API_KEY" }
$m = $null; $t = [Diagnostics.Stopwatch]::StartNew()
while (-not $m -and $t.Elapsed.TotalMinutes -lt 15) { try { $m = Invoke-RestMethod "$url/v1/models" -Headers $h -TimeoutSec 30 } catch { Write-Host "$([int]$t.Elapsed.TotalSeconds) s: $($_.Exception.Message)"; if ([int]$_.Exception.Response.StatusCode -in 401, 403, 404) { break }; Start-Sleep 15 } }
if ($m) { $m.data.id; Invoke-RestMethod "$url/version" -Headers $h } else { Write-Host 'Not ready. Read modal app logs dfilterforge-vllm, then run modal app stop -y dfilterforge-vllm.' }
```

Replace `WORKSPACE` in `$url` as in the Once block. The wait prints each
failed try. It stops at once on 401 or 403 (a wrong key) and on 404 (a
wrong `$url` or no deploy), since waiting cannot fix those, and gives up
after 15 minutes, the server's own startup limit. When it prints `Not
ready`, read the server's log with `modal app logs dfilterforge-vllm`
(Ctrl+C ends it) and end the session as below before anything else.
Otherwise the last line prints the vLLM version, which must be 0.21.0;
give it to the maintainer with the run.

Three rules come from the sessions of 2026-10-08, 2026-10-18 and
2026-10-27:

- Check the network before the deploy. Without the key, `$url/v1/models`
  must return an HTTP status, since Modal's proxy answers 401 itself; a
  TLS reset or a timeout means the network blocks the server. One
  network resets every connection to
  `*.modal.direct` while `api.modal.com` works, so a deploy succeeds there
  and every request fails. Check from PowerShell and from Python's
  `http.client`, the call step's transport, which ignores the Windows
  proxy settings, and use another network, such as a phone hotspot, if
  either gets no status.
- Wake the server before every call, not once per session. It scales to
  zero after 5 idle minutes. Until 2026-10-25 a call that started while it
  was down spent one attempt on every item (dev s17 lost a whole pass that
  way on 2026-10-08), a server lost mid-pass did the same to every
  remaining item, and the 2026-10-18 resume session ran each call under a
  PowerShell watchdog that stopped it at the first failed answer. The call
  step now stops itself at its first HTTP 5xx or 408, timeout or dropped
  connection, with `stop_reason` `transient_failure`, so an outage costs
  one attempt of one item and no watchdog is needed. The resume re-sends
  that item first, so wake the server until `/v1/models` lists the model
  before every resume: each resume into a server that is still down
  spends another attempt of the same item, and a third failure is final
  and scores as `provider_failed`.
- A 503 for the whole 15-minute wait can be Modal's GPU capacity, not
  the server. On 2026-10-27 the first session attempt of the baseline
  rows and the 1.7B repair round got 503 for 15 minutes, and the app's
  log said only that the function was waiting to be scheduled on a
  GPU_L4 worker: no container started and nothing was billed. When the
  log shows only that line, end the session and start it again another
  day from the top of this section (after a stop, `modal app list` gives
  the app's id for `modal app logs <id>`). Never switch the GPU type:
  every row is served on the one L4 stack the self-served note pins.

### Base model: dev, then test

One command per run (paid). Exit 0 means the run is complete. On exit 1,
read the printed `stop_reason`: `transient_failure` means the pass stopped
at its first transient failure (a scaled-down server answers 503); wake
the server again and re-run the same command with `--resume`. Send the
test run only after the dev run is complete; the note fixes that rule.

```powershell
uv run --frozen python scripts/model_run.py call --prepare-dir artifacts/model-eval/dev-qwen3-1.7b-2026-10-07 --run-id dev-qwen3-1.7b-2026-10-07 --config artifacts/modal/qwen3-1.7b.json --max-usd 0.05 --source-revision (git rev-parse --short HEAD) --gate-first --max-attempts 3 --min-interval-seconds 1.0
uv run --frozen python scripts/model_run.py call --prepare-dir artifacts/model-eval/test-qwen3-1.7b-2026-10-07 --run-id test-qwen3-1.7b-2026-10-07 --config artifacts/modal/qwen3-1.7b.json --max-usd 0.10 --source-revision (git rev-parse --short HEAD) --gate-first --max-attempts 3 --min-interval-seconds 1.0
```

Publish each complete run beside its committed prompts and score it offline
in the lab container (no key, no GPU), as for a hosted run:

```powershell
uv run --frozen python scripts/model_run.py publish --run-dir artifacts/model-eval/dev-qwen3-1.7b-2026-10-07/runs/dev-qwen3-1.7b-2026-10-07 --output docs/results/dev-qwen3-1.7b-2026-10-07
docker compose --profile pilot build lab
docker compose --profile pilot run --rm lab score --run-dir /workspace/results/dev-qwen3-1.7b-2026-10-07 --code-revision (git rev-parse --short HEAD)
```

Repeat the first and last lines for `test-qwen3-1.7b-2026-10-07`.

End every session with these two lines, also after a failed run: the first
stops the server at once, where scale to zero would bill 5 more idle
minutes, and leaves no app deployed until the next session's deploy. Then
read the session's GPU time and cost on Modal's usage page and give them to
the maintainer for the note.

```powershell
modal app stop -y dfilterforge-vllm
Remove-Item Env:DFILTERFORGE_MODEL_API_KEY -ErrorAction SilentlyContinue
```

### Training: three seeds

One command per seed (paid), one after another, so the first fills the
weight cache the others read. `--detach` keeps a run going if the shell
disconnects. Each writes `sft-v1-s<seed>/` (adapter, log, run manifest) to
the `dfilterforge-adapters` volume; the last two lines copy a run to
`artifacts/sft/sft-v1-s<seed>/` in the ignored `artifacts/` tree. The
directory must exist first: `modal volume get` into a missing one writes
every file to the same path and fails. To copy a retrained seed again,
delete its old copy first with
`Remove-Item -Recurse -Force artifacts/sft/sft-v1-s<seed>`.

```powershell
modal run --detach modal/train_sft.py --seed 17
modal run --detach modal/train_sft.py --seed 42
modal run --detach modal/train_sft.py --seed 2026
New-Item -ItemType Directory -Force artifacts/sft | Out-Null
modal volume get dfilterforge-adapters sft-v1-s17 artifacts/sft
```

A failed seed is trained again only after
`modal volume rm -r dfilterforge-adapters sft-v1-s<seed>`.

### Adapters: dev, then test

Open a session as above, whose deploy serves every adapter trained by
then, and wait until `$m.data.id` lists `qwen3-1.7b-sft-s17` and the
others. The maintainer first seeds and commits `docs/results/<run id>/` for
each adapter run from the base row's directory, as the note says. Each
seed then gets its own config, and its calls are the base model's with its
run id and config, for example for seed 17 (paid):

```powershell
(Get-Content modal/call-config.json -Raw).Replace("https://WORKSPACE--dfilterforge-vllm-server.us-east.modal.direct", $url).Replace('"Qwen/Qwen3-1.7B"', '"qwen3-1.7b-sft-s17"') | Set-Content -Encoding ascii -NoNewline artifacts/modal/qwen3-1.7b-sft-s17.json
uv run --frozen python scripts/model_run.py call --prepare-dir artifacts/model-eval/dev-qwen3-1.7b-2026-10-07 --run-id dev-qwen3-1.7b-sft-s17-2026-10-07 --config artifacts/modal/qwen3-1.7b-sft-s17.json --max-usd 0.05 --source-revision (git rev-parse --short HEAD) --gate-first --max-attempts 3 --min-interval-seconds 1.0
uv run --frozen python scripts/model_run.py call --prepare-dir artifacts/model-eval/test-qwen3-1.7b-2026-10-07 --run-id test-qwen3-1.7b-sft-s17-2026-10-07 --config artifacts/modal/qwen3-1.7b-sft-s17.json --max-usd 0.10 --source-revision (git rev-parse --short HEAD) --gate-first --max-attempts 3 --min-interval-seconds 1.0
```

Seeds 42 and 2026 follow with `s42` and `s2026` in the names.

### Baseline rows and the 1.7B repair round

The note's Baseline rows and Repair round sections register these runs;
its Rules hold. First, with no key and no GPU, write the schema config
(the base row's with one key added) and copy every prompt set to where
the call step reads it, so the session's keyless check below can reach
them:

```powershell
(Get-Content artifacts/modal/qwen3-1.7b.json -Raw).Replace('"openrouter": null', '"openrouter": null, "response_schema": "typed-ir/1"') | Set-Content -Encoding ascii -NoNewline artifacts/modal/qwen3-1.7b-schema.json
foreach ($id in (Get-ChildItem docs/results -Directory | Where-Object { $_.Name -match '^(dev|test)-qwen3-1\.7b-(schema|fs8)-ord-2026-10-26$|^dev-qwen3-1\.7b-sft-s[0-9]+-(res|bare|cx)-2026-10-07$' }).Name) { New-Item -ItemType Directory -Force "artifacts/model-eval/$id" | Out-Null; Copy-Item "docs/results/$id/prepare.json", "docs/results/$id/prepared" "artifacts/model-eval/$id" -Recurse -Force }
```

Then open a session as above, its keyless check covering every call
below, and wait until `$m.data.id` lists `Qwen/Qwen3-1.7B` and the three
adapters. After the dev repair arms and before the schema rows, wake the
server and send one probe request (paid, one request): dev `mei-0001`'s
C4 prompt under the schema. It must print `completed 200` and then
`parsed`. A `failed` line with 503, 502 or a timeout means the server
was not up: wake it and send the probe again. Anything else stops the
baseline rows and goes to the maintainer.

```powershell
uv run --frozen python -c "import json; from pathlib import Path; from dfilterforge.completions import RequestSettingsV1; from dfilterforge.generation import OutputContractV1, PreparedBatchV1, parse_response; from dfilterforge.model_client import OpenAiCompatibleBackend; c = json.loads(Path('artifacts/modal/qwen3-1.7b-schema.json').read_text()); b = PreparedBatchV1.model_validate_json(Path('docs/results/dev-qwen3-1.7b-schema-ord-2026-10-26/prepared/C4.json').read_bytes()); r = OpenAiCompatibleBackend(c['endpoint_url'], RequestSettingsV1.model_validate(c['settings'])).complete(b.model_copy(update={'prompts': b.prompts[:1]})).completions[0]; print(r.status.value, r.http_status); parse_response(OutputContractV1.TYPED_IR, r.response_text or ''); print('parsed')"
```

The calls are the ones above with each run's id, config and cap, one
command per run (paid). The nine dev repair arms go first, for example:

```powershell
uv run --frozen python scripts/model_run.py call --prepare-dir artifacts/model-eval/dev-qwen3-1.7b-sft-s17-cx-2026-10-07 --run-id dev-qwen3-1.7b-sft-s17-cx-2026-10-07 --config artifacts/modal/qwen3-1.7b-sft-s17.json --max-usd 0.05 --source-revision (git rev-parse --short HEAD) --gate-first --max-attempts 3 --min-interval-seconds 1.0
```

in the order s17, s42, s2026, and within each `res`, `bare`, `cx`. Then
the baseline rows under the corrected ids (the note's Baseline rows,
corrected 2026-10-31), each dev run before its test run, and a test run
only if its dev run's answers are not all one string; the 2026-10-26
test passes are reported not run, and no command here reads them. Every
arm run is done, and since 548084b the call step refuses their prompt
sets, so a session for the corrected rows checks and sends these four
calls alone, after the probe:

```powershell
uv run --frozen python scripts/model_run.py call --prepare-dir artifacts/model-eval/dev-qwen3-1.7b-schema-ord-2026-10-26 --run-id dev-qwen3-1.7b-schema-ord-2026-10-26 --config artifacts/modal/qwen3-1.7b-schema.json --max-usd 0.05 --source-revision (git rev-parse --short HEAD) --gate-first --max-attempts 3 --min-interval-seconds 1.0
uv run --frozen python scripts/model_run.py call --prepare-dir artifacts/model-eval/dev-qwen3-1.7b-fs8-ord-2026-10-26 --run-id dev-qwen3-1.7b-fs8-ord-2026-10-26 --config artifacts/modal/qwen3-1.7b-schema.json --max-usd 0.05 --source-revision (git rev-parse --short HEAD) --gate-first --max-attempts 3 --min-interval-seconds 1.0
uv run --frozen python scripts/model_run.py call --prepare-dir artifacts/model-eval/test-qwen3-1.7b-schema-ord-2026-10-26 --run-id test-qwen3-1.7b-schema-ord-2026-10-26 --config artifacts/modal/qwen3-1.7b-schema.json --max-usd 0.10 --source-revision (git rev-parse --short HEAD) --gate-first --max-attempts 3 --min-interval-seconds 1.0
uv run --frozen python scripts/model_run.py call --prepare-dir artifacts/model-eval/test-qwen3-1.7b-fs8-ord-2026-10-26 --run-id test-qwen3-1.7b-fs8-ord-2026-10-26 --config artifacts/modal/qwen3-1.7b-schema.json --max-usd 0.10 --source-revision (git rev-parse --short HEAD) --gate-first --max-attempts 3 --min-interval-seconds 1.0
```

Exit 0 goes on to the next run. Exit 1 with `stop_reason`
`transient_failure`: wake the server until `/v1/models` answers, then the
same command with `--resume`. Any other stop ends the session (the two
end-of-session lines above) and goes to the maintainer.

After each complete dev run, count its answers (no key; it reads only
that dev run), here for the schema row, then with `fs8`:

```powershell
uv run --frozen python -c "import json, sys; c = json.load(open(sys.argv[1], encoding='utf-8'))['completions']; t = {x['response_text'] for x in c if x['status'] == 'completed'}; print(len(c), 'answers,', len(t), 'distinct')" artifacts/model-eval/dev-qwen3-1.7b-schema-ord-2026-10-26/runs/dev-qwen3-1.7b-schema-ord-2026-10-26/completions/C4.json
```

`1 distinct` holds that row's test run and goes to the maintainer.

While the baseline rows run, the maintainer builds the lab image once,
publishes and scores each dev arm run, writes each dev round and the dev
pool, checks each with `--check`, and reviews them:

```powershell
docker compose --profile pilot build lab
uv run --frozen python scripts/model_run.py publish --run-dir artifacts/model-eval/dev-qwen3-1.7b-sft-s17-cx-2026-10-07/runs/dev-qwen3-1.7b-sft-s17-cx-2026-10-07 --output docs/results/dev-qwen3-1.7b-sft-s17-cx-2026-10-07
docker compose --profile pilot run --rm lab score --run-dir /workspace/results/dev-qwen3-1.7b-sft-s17-cx-2026-10-07 --code-revision (git rev-parse --short HEAD)
docker compose --profile pilot run --rm lab repair --run-dir /workspace/results/dev-qwen3-1.7b-sft-s17-2026-10-07 --code-revision (git rev-parse --short HEAD)
docker compose --profile pilot run --rm lab repair --run-dir /workspace/results/dev-qwen3-1.7b-sft-s17-2026-10-07 --code-revision (git rev-parse --short HEAD) --check
docker compose --profile pilot run --rm lab repair-pool --results-dir /workspace/results --split dev --name qwen3-1.7b-sft --base dev-qwen3-1.7b-sft-s17-2026-10-07 --base dev-qwen3-1.7b-sft-s42-2026-10-07 --base dev-qwen3-1.7b-sft-s2026-2026-10-07 --code-revision (git rev-parse --short HEAD)
docker compose --profile pilot run --rm lab repair-pool --results-dir /workspace/results --split dev --name qwen3-1.7b-sft --code-revision (git rev-parse --short HEAD) --check
```

With no defect, the maintainer writes the nine test arm prompt sets with
`follow-up --plan --arm` from the test plans, commits them, admits them in
a commit of their own and pushes on the owner's word. The owner then
pulls, copies them as above (with `test` in the pattern) and sends the
nine test arm runs in the same order, with `--max-usd 0.10`. If the
session ends first, the test arms run in a later session.

### Field generalization rows

The note's Field generalization rows register these eight runs, the
base row and the three SFT adapters on each field set; its Rules hold. All
eight ran on 2026-12-19, for USD 1.74
([bill](decisions/self-served-runs.md#measured)), and none is due; this section
is the record of how. First, with no key and no GPU, copy each run's prompt set
to where the call step reads it:

```powershell
foreach ($id in (Get-ChildItem docs/results -Directory | Where-Object { $_.Name -match '^(seenfield|newfield)-qwen3-1\.7b(-sft-s[0-9]+)?-2026-12-19$' }).Name) { New-Item -ItemType Directory -Force "artifacts/model-eval/$id" | Out-Null; Copy-Item "docs/results/$id/prepare.json", "docs/results/$id/prepared" "artifacts/model-eval/$id" -Recurse -Force }
```

Then open a session as above, its keyless check covering all eight
calls, and wait until `$m.data.id` lists `Qwen/Qwen3-1.7B` and the three
adapters. The base row answers set A first (paid):

```powershell
uv run --frozen python scripts/model_run.py call --prepare-dir artifacts/model-eval/seenfield-qwen3-1.7b-2026-12-19 --run-id seenfield-qwen3-1.7b-2026-12-19 --config artifacts/modal/qwen3-1.7b.json --max-usd 0.10 --source-revision (git rev-parse --short HEAD) --gate-first --max-attempts 3 --min-interval-seconds 1.0
```

When it is complete, check the gate before any other call: every answer
must carry the session's fingerprint, `vllm-0.21.0-84f508c7` on the
image of 2026-10-08, and none may hold a think block; `$m.data.id` must
still list the three adapters. This reads no score:

```powershell
uv run --frozen python -c "import collections, json, sys; c = [x for x in json.load(open(sys.argv[1], encoding='utf-8'))['completions'] if x['status'] == 'completed']; print(collections.Counter(x.get('system_fingerprint') for x in c), sum('<think>' in (x.get('response_text') or '') for x in c), 'think blocks')" artifacts/model-eval/seenfield-qwen3-1.7b-2026-12-19/runs/seenfield-qwen3-1.7b-2026-12-19/completions/C4.json
```

The other seven calls follow in the note's order, the base row on
`newfield`, then seeds 17, 42 and 2026, each on `seenfield` and then
`newfield`, with each run's id, prepare directory and config (as under
Adapters) and the same cap. Exit 1 with `stop_reason`
`transient_failure`: wake the server, then the same command with
`--resume`. Publish and score each complete run as under Base model.

Once all eight are scored, write each set's reading to
`docs/results/field-v1/reading.json`, then rebuild it and compare it byte
for byte, as CI does:

```powershell
uv run --frozen python scripts/field_reading.py
uv run --frozen python scripts/field_reading.py --check
```

### Preference-stage sampling

Both samplings that the [preference-stage
note](decisions/preference-stage.md#sampling) registers have run, and none is
left to run. This section is the record of how they were made, from the root
of a checkout.

In the first, each SFT seed answered 2,369 training and pool prompts, once
greedily and eight times at temperature 0.8. It needed no deploy, no key and no
call config, since `modal/sample_pool.py` runs vLLM's offline engine in a
function of its own, on the served rows' image, GPU and volumes. It ran on
2026-12-25, seed 17 first and alone, since no session had measured the pace. A
seed took 28 to 30 minutes, and the three cost USD 1.19. Training needs 100
pairs a seed, each a right and a wrong answer to one prompt, and this left
every seed short. So the fallback at the end of this section ran on
2026-12-26, for USD 0.65, and gave every seed enough.

First, free: the volume must hold the three `sft-v1-s<seed>` directories, no
app may be running, and the month's total on
https://modal.com/settings/usage must leave room under the USD 20 limit.

```powershell
modal volume ls dfilterforge-adapters
modal app list
```

Then seed 17 (paid):

```powershell
$env:PYTHONIOENCODING = "utf-8"
modal run --detach modal/sample_pool.py --seed 17
"exit code: $LASTEXITCODE"
```

The engine starts in about five minutes. The log then shows `self-check
passed` and, every 512 prompts, the minutes to go, first at temperature 0.0
and then at 0.8, which has eight times the answers. Three things end the
session, the last two by `modal app stop -y <app id>`:

- `self-check FAILED`: the function ends by itself, and its 40 answers stay on
  the volume. Start no other seed. A rerun needs a correction in the note
  first; until `sampling-1-s17` is off the volume, the same line finds a
  finished run there and does nothing. Before it goes, copy it out as below
  and rename the copy: the note has a failed check's answers published.
- A greedy pass that would take more than 30 minutes: the seed would then take
  about four and a half hours and cost USD 3.70, nine times what it cost on
  2026-12-25. A stopped seed keeps nothing, so stop it early.
- No new line for an hour once the first has come: if the engine's process is
  killed, the function waits for it until its six-hour limit.

A seed is complete when the volume lists its `samples.jsonl` and its
`run_manifest.json` (free):

```powershell
modal volume ls dfilterforge-adapters sampling-1-s17
```

The exit code does not tell. It is the client's: a lost connection gives 1,
Ctrl+C gives 0, and the function goes on after both, as it does when the
terminal closes. `modal app list` then shows its app id and whether it still
runs, and `modal app logs -f <app id>` follows it. Never start a seed again
while it runs, since the second start would delete the first one's files. Once
it has ended, the same line starts a stopped seed over and leaves a finished
one as it is.

Once seed 17 is complete, the other two (paid):

```powershell
foreach ($s in 42, 2026) { modal run --detach modal/sample_pool.py --seed $s; "seed $s exit code: $LASTEXITCODE"; if ($LASTEXITCODE) { break } }
```

Once all three are complete, copy them out (free), and check that no app is
left:

```powershell
New-Item -ItemType Directory -Force artifacts/sampling | Out-Null
foreach ($s in 17, 42, 2026) { modal volume get dfilterforge-adapters "sampling-1-s$s" artifacts/sampling }
modal app list
```

The maintainer labels the runs with tshark in the test image, makes the pairs
and the readings under `docs/results/preference/`, and checks both:

```powershell
docker compose --profile dev build test
foreach ($s in 17, 42, 2026) { docker compose --profile dev run --rm --volume "${PWD}/docs:/workspace/docs" --volume "${PWD}/artifacts:/workspace/artifacts:ro" test python scripts/pool_labels.py --source "artifacts/sampling/sampling-1-s$s" }
docker compose --profile dev run --rm --volume "${PWD}/docs:/workspace/docs" test python scripts/preference_readings.py
docker compose --profile dev run --rm --volume "${PWD}/docs:/workspace/docs:ro" test python scripts/pool_labels.py --check
docker compose --profile dev run --rm --volume "${PWD}/docs:/workspace/docs:ro" test python scripts/preference_readings.py --check
```

If every seed was sampled and `readings.json` says `"enough_pairs":false`, as
the first sampling's does, the registered fallback follows, once. Each seed
answers the 749 prompts that pairs come from 16 times at temperature 1.0, with
no greedy pass. On 2026-12-26 a seed took about 16 minutes, and the three cost
USD 0.65.
Run the same free checks first. Then (paid):

```powershell
$env:PYTHONIOENCODING = "utf-8"
foreach ($s in 17, 42, 2026) { modal run --detach modal/sample_pool.py --seed $s --fallback; "seed $s exit code: $LASTEXITCODE"; if ($LASTEXITCODE) { break } }
```

After `self-check passed` the log has two lines, for 512 and then all 749
prompts, the first after about seven minutes. `self-check FAILED`, or no line
for an hour, ends the session, as above. If the loop stops for another reason,
wait until `modal app list` shows no app still running (it can list a stopped
one for a while), then paste it again: it leaves a finished seed as it is and
starts a stopped one over. A seed is complete when
`modal volume ls dfilterforge-adapters sampling-2-s<seed>` lists
`samples.jsonl` and `run_manifest.json`. Once all three are, copy them out
(free):

```powershell
New-Item -ItemType Directory -Force artifacts/sampling | Out-Null
foreach ($s in 17, 42, 2026) { modal volume get dfilterforge-adapters "sampling-2-s$s" artifacts/sampling }
modal app list
```

The maintainer's lines are the ones above with `sampling-2` for `sampling-1`
and `--sampling 2` on both `preference_readings.py` lines.

### Preference-stage training

Six runs: for each SFT seed, DPO and its control, continued SFT, on the seed's
pairs of the fallback sampling. The [preference-stage
note](decisions/preference-stage.md#training) registers the recipe, the checks
and what a stop means, and `modal/train_preference.py` runs one. A run starts
from `sft-v1-s<seed>/adapter` on the `dfilterforge-adapters` volume and writes
`dpo-v1-s<seed>/` or `ctl-v1-s<seed>/` there: the adapter, `log.jsonl` and
`run_manifest.json`. It needs no deploy, no key and no call config.

The six ran on 2026-12-27 ([records](results/preference/README.md)): a DPO
run trained for 14 to 20 minutes and a control run for 5 to 7, loading not
included. The estimate before them, from SFT's 12 seconds a step on the same
GPU, was 20 to 25 minutes for a DPO run and about 8 for a control run, loading
included, and the six under USD 2. A run is cut off at two hours.

The six train on one image, which Modal builds from `training/uv.lock` when
the rehearsal below starts. Change nothing under `training/` between the
rehearsal that passed and the last run; each run manifest records the image
and the scripts.

First, free: the volume must hold the three `sft-v1-s<seed>` directories and
none named `dpo-v1-` or `ctl-v1-`, no app may be running, and the month's
total on https://modal.com/settings/usage must leave room under the USD 20
limit.

```powershell
modal volume ls dfilterforge-adapters
modal app list
```

Then a rehearsal of each arm (paid): two optimizer steps of a run's own path
on the GPU, which no CPU smoke can run. It is none of the six runs and writes
under `rehearsal/` on the volume, where no run writes. It should take about 6
minutes for DPO and 3 for the control, under USD 0.2 in all; the first also
builds the image, which takes some minutes more.

```powershell
$env:PYTHONIOENCODING = "utf-8"
foreach ($a in "dpo", "control") { modal run --detach modal/train_preference.py --arm $a --seed 17 --rehearsal; "$a rehearsal exit code: $LASTEXITCODE"; if ($LASTEXITCODE) { break } }
```

Each ends with a line such as `{"arm": "dpo", "steps": 2, ...}`, and DPO's
may print `out of memory` once before it, as described below. Copy both out
(free):

```powershell
New-Item -ItemType Directory -Force artifacts/preference | Out-Null
modal volume get dfilterforge-adapters rehearsal artifacts/preference
```

The rehearsal passed if `dpo-v1-s17` and `ctl-v1-s17` under
`artifacts/preference/rehearsal` each hold `run_manifest.json`: go on, and
give the maintainer that directory with the runs' records at the end. If one
does not, start no run and give the maintainer the session's lines and the
directory. That is no run's failure, whatever the lines say. After the fix
the same line rehearses again from scratch; delete the local
`artifacts/preference/rehearsal` before copying the new one out. Start no run
either if DPO's `train_runtime`, the seconds its two steps took, is over 300:
about 70 is expected, and at that pace a run would not fit its two hours.

Then seed 17's DPO run, alone (paid):

```powershell
$env:PYTHONIOENCODING = "utf-8"
modal run --detach modal/train_preference.py --arm dpo --seed 17
"exit code: $LASTEXITCODE"
```

The log shows the trainer's lines, step 1 first and then every fifth step, of
33, 27 and 36 steps for seeds 17, 42 and 2026. `out of memory` is no stop:
the script starts over with half the pairs per device and twice the
accumulation, as registered, up to twice. A DPO run may print it once: at 4
pairs per device the logits of its eight sequences, the reference's and the
gradients come to more than the L4's 22 GiB, by an estimate from the pairs'
lengths. On 2026-12-27 the DPO runs of seeds 17 and 42 printed it once, and
seed 2026's and the rehearsal did not. Four things end the session:

- `stopped, pipeline defect`: a check found the pipeline wrong, so the run
  says nothing about the model. Start no other run. The maintainer fixes the
  defect under a correction in the note; only then is the directory removed,
  with `modal volume rm -r dfilterforge-adapters dpo-v1-s17`, and the run made
  again.
- `stopped, failure`: the run is a failure and is reported as one. It is not
  run again, and the note then reports the stage's primary reading not run.
  Start no other run before the maintainer has read its `stopped.json`.
- A line that says why the command cannot start, with no `stopped` before
  it, such as an adapter that is not the published one: nothing ran and
  nothing was written. Give the line to the maintainer.
- No new line for 30 minutes: stop the function with
  `modal app stop -y <app id>`. A run stopped from outside keeps no record,
  and the same line starts it over.

The same line starts neither a stopped run again nor a finished one, as long
as its directory is on the volume. A run is complete when the volume lists its
`run_manifest.json` (free):

```powershell
modal volume ls dfilterforge-adapters dpo-v1-s17
```

The exit code does not tell, as under sampling. `modal app list` shows whether
the app still runs. Never start a run again while it does, since the second
start would delete the first one's files. Once seed 17's DPO run is complete,
the six in turn (paid); the first is found finished and left as it is:

```powershell
foreach ($r in "dpo 17", "control 17", "dpo 42", "control 42", "dpo 2026", "control 2026") { $a, $s = $r.Split(" "); modal run --detach modal/train_preference.py --arm $a --seed $s; "$a seed $s exit code: $LASTEXITCODE"; if ($LASTEXITCODE) { break } }
```

If the loop stops, read the last run's lines first. After `stopped` or a
command that cannot start, the cases above hold. Otherwise the run was cut
off: wait until `modal app list` shows no app running and paste the loop
again. If the same run is cut off a second time, stop there and give its
lines to the maintainer.

Once all six are complete, copy them out (free), and check that no app is
left:

```powershell
New-Item -ItemType Directory -Force artifacts/preference | Out-Null
foreach ($d in "dpo-v1", "ctl-v1") { foreach ($s in 17, 42, 2026) { modal volume get dfilterforge-adapters "$d-s$s" artifacts/preference } }
modal app list
```

Then read the session's GPU time and cost on Modal's usage page and give them
to the maintainer, who commits the six runs' records.

The maintainer publishes the records in the test image, where `--source` and
`--starts` name the two copies of the volume under `artifacts/`:

```powershell
docker compose --profile dev run --rm --volume "${PWD}/docs:/workspace/docs" --volume "${PWD}/artifacts:/workspace/artifacts:ro" test python scripts/preference_runs.py --source artifacts/preference --starts artifacts/sft
docker compose --profile dev run --rm --volume "${PWD}/docs:/workspace/docs:ro" test python scripts/preference_runs.py --check
```

The first line copies each run's `run_manifest.json` and `log.jsonl` to
`docs/results/preference/training/<run>/`, with `out_of_memory.jsonl` where a
run halved its batch, and writes two files beside the six folders:
`adapters.sha256`, the digests of each adapter's weights and config, and
`unchanged.json`, how many entries of each adapter still hold the value its
SFT start has. It counts those from the two adapters, which stay in
`artifacts/`, and reads nothing under `rehearsal/`. It writes nothing unless
the six pass the checks of the second line, which CI runs: each run's arm,
seed, pairs, start and steps, one image, one set of libraries and one copy of
each script across the six, the two arms' recipes, DPO's first rewards and
every logged loss and gradient norm. A run that stopped as a failure is
published by its `stopped.json` and the log so far, and both lines then say
that the primary reading is reported not run. A pipeline defect, a run cut
off and a run not made are not published, and neither are the other five
until that run is settled: the script publishes six runs or none, so after a
failure the others still have to end before any record is committed.

A run is finished once its `run_manifest.json` is written
([entry of 2026-12-27](decisions/preference-stage.md#results-and-corrections)).
If its process then dies of a fault of its own, the `modal run` line ends
with an error and the directory holds `stopped.json` beside the manifest.
That run is finished: leave its directory as it is. The first line publishes
the two files, and each line names the run and the signal. Any other
`stopped.json` beside a manifest is reported, and nothing is published.

One thing the script leaves to the note. A correction that changes a script
under `training/` after some runs have finished leaves two copies of it among
the six, and the check reports that: the correction's entry says what becomes
of the finished runs.

### Preference-stage evaluation

The note's [Preference stage
rows](decisions/self-served-runs.md#preference-stage-rows) register these
runs: each of the six adapters answers the dev prompts and then the test
prompts, C4 alone, 912 requests in all. All twelve ran on 2026-12-27, in 62
minutes for USD 0.84, and none is due; this section is the record of how.
Four more runs, the base model and the SFT adapters, would have gone only if
the deploy had built a new image, and it built none. Its Rules hold.
First, with no key and no GPU, write each adapter's config and copy each run's
prompt set to where the call step reads it:

```powershell
foreach ($a in "dpo", "ctl") { foreach ($s in 17, 42, 2026) { (Get-Content artifacts/modal/qwen3-1.7b-sft-s17.json -Raw).Replace("qwen3-1.7b-sft-s17", "qwen3-1.7b-$a-s$s") | Set-Content -Encoding ascii -NoNewline "artifacts/modal/qwen3-1.7b-$a-s$s.json" } }
foreach ($id in (Get-ChildItem docs/results -Directory | Where-Object { $_.Name -match '^(dev|test)-qwen3-1\.7b-.+-2026-12-27$' }).Name) { New-Item -ItemType Directory -Force "artifacts/model-eval/$id" | Out-Null; Copy-Item "docs/results/$id/prepare.json", "docs/results/$id/prepared" "artifacts/model-eval/$id" -Recurse -Force }
```

Then open a session as above, its keyless check covering every call, and
wait until `$m.data.id` lists the six adapters. If the deploy's output shows
an image build, the note's image rule holds: the four `-img` runs go first
among the dev passes and first among the test passes, with the base and SFT
configs, and the session's first reply sets the fingerprint. If it shows one
after an earlier session has sent any of these runs, stop the app and send
nothing: runs of two images are not read together (the note's Image item),
and a fingerprint names vLLM's version and configuration, so it may not tell
the two apart. Every dev pass goes before any test pass, seeds 17, 42 and
2026 in turn, DPO before control, for example (paid):

```powershell
uv run --frozen python scripts/model_run.py call --prepare-dir artifacts/model-eval/dev-qwen3-1.7b-dpo-s17-2026-12-27 --run-id dev-qwen3-1.7b-dpo-s17-2026-12-27 --config artifacts/modal/qwen3-1.7b-dpo-s17.json --max-usd 0.05 --source-revision (git rev-parse --short HEAD) --gate-first --max-attempts 3 --min-interval-seconds 1.0
```

Then the gate, run by run. It sets a run's dev answers against the base row's
of 2026-10-07 and reads no score:

```powershell
uv run --frozen python -c "import collections, json, sys; from dfilterforge.self_check import self_check; run, base = (json.load(open(p, encoding='utf-8'))['completions'] for p in sys.argv[1:]); done = [x for x in run if x['status'] == 'completed']; print(collections.Counter(x.get('system_fingerprint') for x in done), len({x.get('response_text') for x in done}), 'different answers', self_check(*([x.get('response_text') or '' for x in c] for c in (run, base))))" artifacts/model-eval/dev-qwen3-1.7b-dpo-s17-2026-12-27/runs/dev-qwen3-1.7b-dpo-s17-2026-12-27/completions/C4.json docs/results/dev-qwen3-1.7b-2026-10-07/completions/C4.json
```

The run's test pass is sent if its dev pass is complete, every completed
reply carries the session's fingerprint, `vllm-0.21.0-84f508c7` on the image
of 2026-10-08, there are at least two different answers, `parsed` is at least
`served_parsed`, the base row's 28, `thinking` is 0, and `$m.data.id` still
lists the six adapters; `distinct`, which counts a lost item as an answer,
and `equal` are not part of this gate. A run that fails waits for a later
session, and the maintainer looks for a defect first. The test passes go in
the dev passes' order, with each run's `test-` id and `--max-usd 0.10`. Exit
1 with `stop_reason` `transient_failure`: wake the server, then the same
command with `--resume`. Publish and score each complete run as under Base
model.

After a session that reused the image, the maintainer removes the eight unsent
`-img` directories from `docs/results`, since one left there tells the script
below that the session ran on a new image. Once the test passes are scored,
write the reading and the ladder to `docs/results/preference/ladder.json`,
then rebuild it and compare it byte for byte, as CI does:

```powershell
uv run --frozen python scripts/preference_ladder.py
uv run --frozen python scripts/preference_ladder.py --check
```

### List-consistency rows

The [list-consistency note](decisions/list-consistency.md) registers these
runs: three adapters trained on consistent field lists answer the dev, test
and field-set prompts, and every row answers the field sets under flipped
lists. The three trainings and all 26 runs ran on 2027-01-01, for USD 6.12
([bill](decisions/self-served-runs.md#measured)), and none is due; this section
is the record of how. What they are made from is written in the test image, with
no key: the training set, the entries of the flipped lists, and the snapped
answers' scores.

```powershell
docker compose --profile dev run --rm --volume "${PWD}/data:/workspace/data" test python scripts/sft_dataset.py --lists consistent
docker compose --profile dev run --rm --volume "${PWD}/data:/workspace/data" test python scripts/full_list_data.py
docker compose --profile dev run --rm --volume "${PWD}/docs:/workspace/docs" test python scripts/name_snap.py
```

The six prompt sets are made in the test image too, four as under Hosted model
run with `--conditions C4`, and each field set once more with flipped lists:

```powershell
docker compose --profile dev run --rm --volume "${PWD}/artifacts:/workspace/artifacts" test python scripts/model_run.py prepare --split newfield --conditions C4 --list-arm flipped --output-dir /workspace/artifacts/model-eval/newfield-qwen3-1.7b-flip-2026-12-31 --source-revision YOUR_REVISION
```

Only the runs the note names may send a flipped set. The call does not check
that, and the reading takes no other.

The three trainings come first (paid), as under Training, one after another.
One that fails is not run again here (the note, Runs). One that the platform
stops is: Modal restarts a preempted one by itself, and after a timeout
`modal volume rm -r dfilterforge-adapters lcs-v1-s<seed>` comes first. Each
writes `lcs-v1-s<seed>/` to the volume:

```powershell
modal run --detach modal/train_sft.py --arm lcs --seed 17
modal run --detach modal/train_sft.py --arm lcs --seed 42
modal run --detach modal/train_sft.py --arm lcs --seed 2026
New-Item -ItemType Directory -Force artifacts/lcs | Out-Null
foreach ($s in 17, 42, 2026) { modal volume get dfilterforge-adapters "lcs-v1-s$s" artifacts/lcs }
```

The maintainer publishes each run's `run_manifest.json` and `log.jsonl` under
`docs/results/lcs-v1/lcs-v1-s<seed>/`, and the digests of the adapters'
weights and configs in `docs/results/lcs-v1/adapters.sha256`.

Then, with no key and no GPU, write each new adapter's config and copy each
run's prompt set to where the call step reads it:

```powershell
foreach ($s in 17, 42, 2026) { (Get-Content artifacts/modal/qwen3-1.7b-sft-s17.json -Raw).Replace("qwen3-1.7b-sft-s17", "qwen3-1.7b-lcs-s$s") | Set-Content -Encoding ascii -NoNewline "artifacts/modal/qwen3-1.7b-lcs-s$s.json" }
foreach ($id in (Get-ChildItem docs/results -Directory | Where-Object { $_.Name -match '-qwen3-1\.7b(-(sft|lcs)-s[0-9]+)?(-flip)?-2026-12-31$' }).Name) { New-Item -ItemType Directory -Force "artifacts/model-eval/$id" | Out-Null; Copy-Item "docs/results/$id/prepare.json", "docs/results/$id/prepared" "artifacts/model-eval/$id" -Recurse -Force }
```

Open a session as above, its keyless check covering every call. A deploy that
builds an image sends nothing: stop the app and tell the maintainer. Wait
until `$m.data.id` lists the three SFT adapters and each new one whose
training did not fail. The new adapters' dev passes go first, for example
(paid):

```powershell
uv run --frozen python scripts/model_run.py call --prepare-dir artifacts/model-eval/dev-qwen3-1.7b-lcs-s17-2026-12-31 --run-id dev-qwen3-1.7b-lcs-s17-2026-12-31 --config artifacts/modal/qwen3-1.7b-lcs-s17.json --max-usd 0.05 --source-revision (git rev-parse --short HEAD) --gate-first --max-attempts 3 --min-interval-seconds 1.0
```

The gate is the note's, read run by run with the line under Preference-stage
evaluation. The other passes follow in the note's order with `--max-usd 0.10`.
Exit 1 with `stop_reason` `transient_failure`: wake the server, then the same
command with `--resume`. Publish and score the runs as under Base model once
each of the 26 is complete or has its reason in
`docs/results/list-consistency/not-run.json`: with only some of them scored the
reading's check exits 2 (`run_not_resolved`). That file is
`{"schema_version": "list-consistency-not-run/1.0", "runs": {"<run id>": "<reason>"}}`,
with the registered id also where the `-r2` re-run was lost. Then snap the new adapters'
answers with the third line of this section, and write the reading to
`docs/results/list-consistency/reading.json`:

```powershell
uv run --frozen python scripts/list_consistency.py
uv run --frozen python scripts/list_consistency.py --check
```

## Judge study

The [judge note](decisions/judge-study.md) registers the study and its
order; `scripts/judge_study.py` runs each step. Every line runs in Windows
PowerShell 5.1 at the root of a checkout of `judge-study` at its pushed
head, which holds the runner and every correction, until that branch
merges. Only `call` sends requests, and only with
`DFILTERFORGE_MODEL_API_KEY` set, as the note's Commands section sets and
removes it. Run each call line once without the key first: it must stop
at `api_key_missing` (exit 2). Since the note's correction of 2026-10-21
the runner sends the `judge-v2` prompts and keeps its runs only under
`artifacts/judge-v2/` and `docs/results/judge-v2/`; the judge-v1 dev
check stays in `docs/results/judge-v1/dev/`.

```powershell
uv run --frozen python scripts/judge_study.py dry-run --split dev --config docs/decisions/evidence/judge/configs/deepseek-v4-pro-0813_deepinfra_judge.json --max-usd 0.40
uv run --frozen python scripts/judge_study.py dry-run --split test --config docs/decisions/evidence/judge/configs/deepseek-v4-pro-0813_deepinfra_judge.json --max-usd 1.50
uv run --frozen python scripts/judge_study.py call --split dev --config docs/decisions/evidence/judge/configs/deepseek-v4-pro-0813_deepinfra_judge.json --max-usd 0.40
uv run --frozen python scripts/judge_study.py call --split dev --config docs/decisions/evidence/judge/configs/deepseek-v4-pro-0813_deepinfra_judge.json --max-usd 0.40 --resume
uv run --frozen python scripts/judge_study.py call --split dev --config docs/decisions/evidence/judge/configs/deepseek-v4-pro-0813_gmicloud_judge.json --max-usd 0.40
uv run --frozen python scripts/judge_study.py call --split test --config docs/decisions/evidence/judge/configs/deepseek-v4-pro-0813_deepinfra_judge.json --max-usd 1.50
uv run --frozen python scripts/judge_study.py publish --split dev --route deepinfra
uv run --frozen python scripts/judge_study.py publish --split test --route deepinfra
uv run --frozen python scripts/judge_study.py table
uv run --frozen python scripts/judge_study.py table --check
```

In order: the two dry runs, which need no key and write nothing; the dev
check on DeepInfra (paid), and its resume after exit 1 once the network
works, or after exit 3 for HTTP 401, 402 or 403 once fixed; the dev check
sent again from scratch on GMICloud, only when the published DeepInfra
check counts a request `failed` and the maintainer has moved it to
`docs/decisions/evidence/judge/dev-deepinfra/` (J2); the test study (paid),
which the runner sends only on the route J2 leaves standing, DeepInfra or,
after J2's re-run, GMICloud with its config, and never on the other route
once one holds a test run; then the maintainer's publish lines,
`--route gmicloud` after J2's re-run, and the table and its check. Exit
codes: 0 done; 1 requests pending after three timeouts or transport errors
in a row (`unreachable`) or Ctrl-C, or a table that differs from its
rebuild; 2 refused before any request; 3 stopped by HTTP 401, 402 or 403,
the thinking gate or the cap.

## Reworded requests

The [preference-stage
note](decisions/preference-stage.md#reworded-requests-amendment-of-2026-12-23)
registered two pilots of 30 rows and a full run. Both pilots went on
2026-12-25 and failed, so nothing more is sent: `scripts/reword_pool.py`
stays as the record of how they were sent, and its `call` refuses both
before it reads a key.

`scripts/reword_data.py` applies the note's rules to a pilot's committed
replies in the test image, which holds the pinned tshark and its own copy of
the rules. CI runs the two check lines below; the last prints the kept
rewordings beside their rows' requests and filters, to set against
`reading.json`:

```powershell
docker compose --profile dev build test
docker compose --profile dev run --rm --volume "${PWD}/docs:/workspace/docs:ro" test python scripts/reword_data.py --run pilot-1 --check
docker compose --profile dev run --rm --volume "${PWD}/docs:/workspace/docs:ro" test python scripts/reword_data.py --run pilot-2 --check
docker compose --profile dev run --rm --volume "${PWD}/docs:/workspace/docs:ro" test python scripts/reword_data.py --run pilot-2 --sheet
```
