# Local-model harness experiment

This experiment evaluates changes to the engine's model adapter and intake prompt.
The application's default providers and production workflow are unchanged.
Completed [paired results and failure examples](results/harness-ab-2026-12-13/README.md):
baseline 14/30, constrained 15/30, constrained + checklist 15/30. Contract failures
disappear, but generation accuracy does not improve and latency increases.

## Components selected

| Component | What is used | Provenance |
| --- | --- | --- |
| LM Format Enforcer | Actual cloned Python library, connected to Transformers `prefix_allowed_tokens_fn` | MIT, version 0.11.3, commit `48d4708f097846bff957c98986bc4f1561024c25` |
| Anthropic autonomous-coding | Design reference for a completeness checklist; original MAGI prompt wording | Commit `e8af19b80b483eb805b54e1559a3498a32006535` |

The two repositories were cloned to `.iac-agent/vendor/`. The small LM Format
Enforcer package is also retained in `vendor-lmfe/`, with its license and per-file
hashes in `provenance.json`. Builds verify those hashes, bundle only its Python
sources and retain its MIT license in the uploaded dataset. The Anthropic SDK,
coding agent, shell tools, prompts and browser are not executed in this experiment.
The checklist variant tests a prompt technique, not the full Claude Code harness.

Sources: [LM Format Enforcer](https://github.com/noamgat/lm-format-enforcer),
[Anthropic quickstart](https://github.com/anthropics/claude-quickstarts/tree/main/autonomous-coding),
[Anthropic harness explanation](https://www.anthropic.com/research/effective-harnesses-for-long-running-agents).

## Paired protocol

All variants receive the same 30 development/regression cases, Qwen2.5-3B-Instruct
revision, FP16 precision, greedy decoding, 512-token output cap and existing engine
budgets. Two separate GPU workers process disjoint case IDs; each worker loads the
same model once and executes the variants in a fixed order:

1. `baseline` → `full.json`: existing prompts and unconstrained greedy decoding.
2. `lmfe` → `full_lmfe.json`: the same prompts, with JSON-schema token filtering.
3. `lmfe_checklist` → `full_lmfe_checklist.json`: token filtering plus a completeness
   checklist appended only to the intake extraction prompt.

The schemas enforce allowed keys, types, required structure and applicable length
limits for intake, clarification, architecture and typed writer bindings. They do
not force correct region IDs, literal CIDRs, instance types or expected decisions.
Unknown intake facts remain optional. The writer schema derives types from the
already supplied `binding_example`, without forcing its values. Existing catalog
and HCL validators still judge correctness and can reject valid JSON.

Tokenizer-prefix data is cached once per loaded model. The enforcer derives the
string alphabet from the tokenizer, so Vietnamese remains available. Its setup
time is reported separately. Token filtering does not guarantee a complete response
before the token/time cap, nor does it guarantee correct requirement extraction.

The independent evaluator receives hidden expected labels; model calls receive
only operational prompts/context. The fixture sanity check runs before GPU model
evaluation and its score is excluded. Inspection cases do not call the model and
are reported separately. This small internal synthetic development set is not an
independent holdout; results support regression claims on these cases only.

## Run

From the engine repository:

```bash
.venv/bin/python -m pip install -r experiments/kaggle-local-model/requirements-test.txt
.venv/bin/python -m unittest tests.test_kaggle_experiment -v
.venv/bin/python experiments/kaggle-local-model/prepare.py \
  --owner YOUR_KAGGLE_USERNAME --slug magi-aws-harness-ab-UNIQUE \
  --selection pilot --shards 2 --modes full \
  --harnesses baseline lmfe lmfe_checklist --trace-stream --max-seconds 2400 \
  --output .iac-agent/harness-NEW
.venv/bin/kaggle datasets create -p .iac-agent/harness-NEW/dataset --keep-tabular
.venv/bin/kaggle kernels push -p .iac-agent/harness-NEW/kernel \
  --accelerator NvidiaTeslaT4 --timeout 3600
.venv/bin/python experiments/kaggle-local-model/stream.py \
  --kernel YOUR_KAGGLE_USERNAME/magi-aws-harness-ab-UNIQUE \
  --output .iac-agent/harness-NEW/stream --langsmith-env .env.compose
```

If the environment has no pip, use `uv pip install --python .venv/bin/python -r ...`
for the local test dependencies. GPU packages are installed by the notebook.
Kaggle may reject submission while account GPU sessions are full; a rejected push
does not create a queued/running notebook.

After completion, download and extract `results.zip`, then compare the grades:

```bash
.venv/bin/kaggle kernels output YOUR_KAGGLE_USERNAME/magi-aws-harness-ab-UNIQUE \
  -p .iac-agent/harness-NEW/download --file-pattern '^results[.]zip$' --page-size 200
.venv/bin/python experiments/kaggle-local-model/compare_harness.py \
  --input .iac-agent/harness-NEW/results --output .iac-agent/harness-NEW/harness-comparison.json
.venv/bin/python experiments/kaggle-local-model/trace_io.py \
  --env .env.compose --input .iac-agent/harness-NEW/results \
  --out .iac-agent/harness-NEW/stream/langsmith.json \
  --experiment magi-aws-harness-ab-UNIQUE --expected-roots 90
```

Use the same `stream/langsmith.uploads.jsonl` receipt file for the live relay and
final synchronization. Acknowledged source batches are skipped during archive
upload. There are 90 case roots for 30 cases × 3 variants, with original trace IDs,
timestamps, model inputs/outputs and token counts. Filter by `mode` or `harness`.

## Interpretation and tests

Compare pass rate, model-only cases, false successes (engine says `SUCCEEDED` but
independent grade fails), terminal invalid-output errors, validation diagnostics,
calls, tokens and summed case latency. The comparison also lists improved and
regressed case IDs. Lower format errors alone are insufficient evidence of better
requirements understanding. Domain-validator errors may include semantically
incorrect design/binding values; they are not all JSON-format errors.

Latency sums are not elapsed notebook time. Warm-up, fixed variant order, trace
export and GPU variation affect latency. Always report the recorded enforcer setup
cost and avoid claiming broad speed gains from this small sample.

CPU tests exercise the actual cloned parser with Vietnamese and invalid inputs,
check that constraints allow values different from examples, verify source hashes,
rebuild Kaggle-expanded archives, enforce paired/complete shard merging and verify
OTLP parent IDs, redaction, tokens, live frame assembly and upload deduplication.
The real Kaggle run is the Transformers/GPU integration check. No AWS deployment,
Terraform CLI or scanner result is implied by these tests.
