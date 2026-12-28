# Kaggle local-model pilot

For the cloned LM Format Enforcer integration, three-way paired comparison,
source pins, test dependencies and interpretation, see [HARNESS.md](HARNESS.md).
Completed [full 1,000-case baseline and failure analysis](results/system1000-2026-12-13/README.md).
Completed [harness A/B results and agent examples](results/harness-ab-2026-12-13/README.md).
The next [Intake redesign experiment](INTAKE.md) compares concise extraction,
quoted evidence and deterministic preservation of user values.
The [instruction and few-shot experiment](PROMPTS.md) compares revised extraction
rules and eight demonstrations using the model's existing native chat template.
Completed [prompt pilot and frozen holdout results](results/prompt-ab-2026-12-18/README.md).

## Qwen Planner and public AWS Knowledge MCP

[Results and replay data from the 27 December experiment](results/planner-mcp-2026-12-27/README.md).

The original corpus runner disables knowledge retrieval. Use the separate probe to measure tool selection. It runs Qwen2.5-3B-Instruct at the pinned pilot revision on three synthetic designs. The baseline receives the current Planner prompt. The explicit variant additionally asks for one documentation search before finalizing. The worker uses the same finite JSON token filter and 900-character reference bound as the SageMaker handler and engine. Only an exact allowlisted action with empty arguments can trigger the public AWS documentation request. The worker constructs the search from service names and sends no credentials.

Run the following from the engine root. Use a new private kernel slug and a fresh output directory. Pushing the kernel consumes Kaggle GPU quota. Review the generated two files before pushing.

```bash
work=.iac-agent/planner-run
owner=YOUR_KAGGLE_USERNAME
slug=YOUR_NEW_PRIVATE_SLUG
.venv/bin/python experiments/kaggle-local-model/prepare_planner.py --owner "$owner" --slug "$slug" --output "$work/kernel"
.venv/bin/kaggle kernels push -p "$work/kernel" --accelerator NvidiaTeslaT4 --timeout 1200
.venv/bin/kaggle kernels status "$owner/$slug"
# After completion
.venv/bin/kaggle kernels output "$owner/$slug" -p "$work/download" --file-pattern '^planner-report[.]json$'
.venv/bin/python experiments/kaggle-local-model/verify_planner.py "$work/download/planner-report.json"
```

For a CPU run, add `--cpu` when preparing the kernel and omit `--accelerator NvidiaTeslaT4` when pushing it. Use `--timeout 1800` for the CPU job. CPU runs use FP32 with up to 180 seconds per generation, while T4 runs use FP16 with 60 seconds. Report the device with each result.

`selected` records a valid tool request. `mcp` distinguishes a successful remote response from an error or a skipped call. `local` replays the recorded model decisions through the engine's allowlist and design validator without making another network request. A valid design may have zero tool calls. An explicit instruction tests capability separately from voluntary selection. This small experiment isolates planning with frozen requirements, one available tool and greedy decoding. It excludes intake, model retries, writing Terraform, deployment and general model quality.

## Live LangSmith tracing

New notebooks can use `--trace-stream` when building. This also enables file
recording. Run the host relay while the notebook is queued/running:

```bash
.venv/bin/python experiments/kaggle-local-model/stream.py \
  --kernel YOUR_KAGGLE_USERNAME/YOUR_KERNEL_SLUG \
  --output .iac-agent/YOUR_BUILD/stream --langsmith-env .env.compose
```

Closed spans are encoded into small checksum-verified gzip/OTLP frames in Kaggle's
live SSE logs. The host immediately forwards the original protobuf to LangSmith;
no LangSmith key is stored in the notebook or dataset. `live-tracing.json` records
acknowledged span/batch counts, and `progress.json` records completed case variants.
Kaggle queue time, per-case flush and the SSE connection affect display latency.
The relay reconnects and deduplicates replayed batches. If the host/connection is
unavailable, original file batches remain in `results.zip` for synchronization.
Use `--out .iac-agent/YOUR_BUILD/stream/langsmith.json` during final upload to reuse
the live relay's `langsmith.uploads.jsonl` acknowledgements.

Older notebooks built with `--trace` only record files and become visible after
completion/upload. Enabling a relay cannot add live frames to an already running
notebook built without `--trace-stream`.

## Full 1,000-case notebook and LangSmith

The full-corpus workflow runs disjoint shards in separate processes on Kaggle's
two T4 GPUs. `launch.py` merges case IDs, rejects duplicate/unexpected IDs, checks
completion and saves one `results.zip`, including HCL, diagnostics and actual OTLP
trace batches. The model revision is pinned to the pilot revision for the default
Qwen model. Direct engine generation is evaluated; app conversation intake remains
outside this experiment.

```bash
.venv/bin/python experiments/kaggle-local-model/prepare.py \
  --owner YOUR_KAGGLE_USERNAME \
  --slug magi-aws-system1000-local-langsmith-20261213 \
  --selection all --shards 2 --trace --modes full --max-seconds 7200 \
  --output .iac-agent/kaggle-system1000-langsmith-NEW
.venv/bin/kaggle datasets create \
  -p .iac-agent/kaggle-system1000-langsmith-NEW/dataset --keep-tabular
.venv/bin/kaggle kernels push \
  -p .iac-agent/kaggle-system1000-langsmith-NEW/kernel \
  --accelerator NvidiaTeslaT4 --timeout 10800
.venv/bin/kaggle kernels output \
  YOUR_KAGGLE_USERNAME/magi-aws-system1000-local-langsmith-20261213 \
  -p .iac-agent/kaggle-system1000-langsmith-NEW/download \
  --file-pattern '^results[.]zip$' --page-size 200
```

After extracting `results.zip` to the local experiment folder, upload the recorded
spans with credentials kept in the host's `.env.compose`:

```bash
.venv/bin/python experiments/kaggle-local-model/trace_io.py \
  --env .env.compose \
  --input .iac-agent/kaggle-system1000-langsmith-NEW/results \
  --out .iac-agent/kaggle-system1000-langsmith-NEW/langsmith.json \
  --experiment magi-aws-system1000-local-langsmith-20261213 --expected-roots 1000
```

The model runs entirely on Kaggle after downloading weights. Real trace/span IDs,
parent relationships, original timestamps, model inputs/outputs and token usage are
recorded during inference. This is not a reconstruction from summary logs.
`trace_io.py` sends those original protobuf batches to LangSmith and reads them back
to verify root count, trace IDs, model-call count and parent-tree integrity.
Upload receipts allow retry without resending acknowledged batches.

No LangSmith credential is uploaded to Kaggle. In file-only mode, traces become
visible after host synchronization; live mode is described above.
Filter by thread ID / `experiment_id`, then by case ID;
each `kaggle.case` root has workflow/model children and the independent grade.
Failed cases are marked with their diagnostic even if the engine itself published
an incorrect success. These traces show observable inputs, outputs, checks and
timings; they do not contain hidden model reasoning. No hosted LLM API is called.

The pilot below retains its original settings and saved reports. New runs may opt
into file tracing with `--trace`; a full corpus defaults to `full` mode only.

This experiment runs the real engine with a local Transformers model on a Kaggle
GPU. It does not change the application's providers or load any `.env` file.
Completed pilot: [2026-12-13 results and failure analysis](results/2026-12-13/README.md).
Default model: [Qwen/Qwen2.5-3B-Instruct](https://huggingface.co/Qwen/Qwen2.5-3B-Instruct),
FP16 on GPU 0, greedy decoding, 512 output tokens, 4,096 total token cap. The model
revision and actual package/GPU versions are recorded after loading. Weights are
downloaded at startup; subsequent model inference runs inside the Kaggle machine.

## Dataset and protocol

`prepare.py` selects 30 reproducible cases from `eval/system-1000.json` with seed
20261213: 12 generation, 6 clarification, 9 refusal and 3 inspection cases, ten at
each difficulty. Generation includes all four catalog families at each difficulty.
The selection favors different categories within each task/difficulty stratum.
This small sample is deliberately balanced, not a population-weighted score for
the full corpus. This internal synthetic dataset is not an external benchmark.

The same cases run with `full` and `catalog_fast`. Both use model intake;
`catalog_fast` derives design/bindings deterministically unless repair is needed.
The independent existing evaluator reads generated HCL and checks hidden labels.
Expected labels, case IDs, categories and reference code are not sent to the model.
Inspection cases use the parser and are reported separately from model cases.
The fixture baseline must pass before the model is loaded; its results are saved
separately and are not counted as model quality.

Each case has a persisted result, progress timestamps, model-call/token counts and
a cooperative budget of 8 model calls, 4 tools and 120 seconds. Generation calls
have a 60-second cap. The experiment stops starting cases after 1,200 seconds;
partial reports explicitly record `complete: false`. The Kaggle run additionally
has a 1,800-second limit, including dependency installation and model download.
Successful outputs retain the actual HCL and check reports. JSON/schema failures
are retained rather than repaired by an extra preprocessing layer in the adapter.

Pricing and MCP are disabled; tracing is opt-in. Validation uses the catalog/HCL profile;
Terraform CLI, security scanners and AWS deployment are not evaluated.

## Build and run

From the engine repository, using its configured Kaggle CLI:

```bash
.venv/bin/python -m unittest discover -s tests -p test_kaggle_experiment.py -v
.venv/bin/python experiments/kaggle-local-model/prepare.py \
  --owner YOUR_KAGGLE_USERNAME --output .iac-agent/kaggle-pilot-NEW
.venv/bin/kaggle datasets create \
  -p .iac-agent/kaggle-pilot-NEW/dataset --keep-tabular
.venv/bin/kaggle kernels push \
  -p .iac-agent/kaggle-pilot-NEW/kernel \
  --accelerator NvidiaTeslaT4 --timeout 1800
.venv/bin/kaggle kernels status YOUR_KAGGLE_USERNAME/magi-aws-local-model-pilot-20261213
.venv/bin/kaggle kernels logs YOUR_KAGGLE_USERNAME/magi-aws-local-model-pilot-20261213
.venv/bin/kaggle kernels output YOUR_KAGGLE_USERNAME/magi-aws-local-model-pilot-20261213 \
  -p .iac-agent/kaggle-pilot-NEW/output --page-size 200
```

Use a new output directory and `--slug` for a separate experiment. Kernels and
datasets are private by default in this workflow. Only allowlisted engine sources,
synthetic cases, experiment helpers and licenses are uploaded. Harness builds also
include the pinned LM Format Enforcer Python sources and MIT license. Source/dataset hashes
are recorded; no credentials, local databases or existing artifacts are bundled.
If Kaggle expands the source ZIP when mounting the dataset, the notebook verifies
every expanded source hash and reconstructs the exact original ZIP in its working
directory before running. This behavior has a local regression test.
Internet access is needed for dependencies and model weights; GPU quota and any
Kaggle account verification requirements still apply.

## Outputs

- `fixture-baseline.json`: deterministic evaluator sanity check.
- `environment.json`: model revision, GPU, package versions and source hashes.
- `full.json`, `catalog_fast.json`: independent case results and stage aggregates.
- `comparison.json`, `cases.csv`: summaries, completion and task/difficulty breakdowns.
- `model-calls.jsonl`: stage, latency, input/output tokens and actual model outputs.
- `schema-errors.jsonl`: domain-schema diagnostics when present.
- `artifacts/<mode>/<case-id>/`: generated Terraform, diagrams and check evidence.

`REQUIREMENTS` includes extraction and any clarification-wording calls. `DESIGN`
and `GENERATING` isolate Planner and Writer calls. Compare time and failure rates,
not only overall pass rates: parser-only inspection and correct refusal do not
demonstrate broader generation capability. Full runs execute first; per-call
latency comparisons can include warm-up/order effects.

References: [Kaggle kernel metadata](https://github.com/Kaggle/kaggle-cli/blob/main/docs/kernels_metadata.md),
[Kaggle CLI execution](https://github.com/Kaggle/kaggle-cli/blob/main/docs/kernels.md).
