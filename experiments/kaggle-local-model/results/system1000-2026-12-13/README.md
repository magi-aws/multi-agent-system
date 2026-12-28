# Full 1,000-case local Qwen baseline — 2026-12-13

Completed private [Kaggle notebook](https://www.kaggle.com/code/phanmnhtn/magi-aws-system1000-local-langsmith-20261213),
version 1. Both workers completed 500 disjoint cases; the merge verified 1,000
unique IDs against the frozen selection manifest. This run uses the original
engine/model adapter, without LM Format Enforcer or the checklist prompt.

| Task | Passed | Total | Pass rate |
| --- | ---: | ---: | ---: |
| Generate infrastructure | 215 | 500 | 43.0% |
| Ask for clarification | 101 | 200 | 50.5% |
| Reject unsupported requirements | 93 | 220 | 42.3% |
| Inspect HCL, without a model call | 80 | 80 | 100% |
| Overall | 489 | 1,000 | 48.9% |
| Cases that exercise the model | 409 | 920 | 44.5% |

The engine reported `SUCCEEDED` on 159 independently incorrect cases: 100
generation cases, 31 cases requiring clarification and 28 unsupported requests.
Self-reported success therefore substantially overstates actual task correctness.

There were 195 terminal `MODEL_OUTPUT_INVALID` cases and 462 validation failures
including retries: 423 requirement-extraction schema failures and 39
clarification-wording failures. All occurred in `REQUIREMENTS`; no Planner/Writer
schema-validation failure was recorded. There were no JSON decoding errors;
three generation calls reached the output-token cap. Valid JSON alone was not
sufficient to satisfy the engine's typed contract.

| Model stage | Calls | Summed model seconds |
| --- | ---: | ---: |
| Requirements, including question wording | 1,351 | 4,503.126 |
| Planner | 374 | 268.554 |
| Writer | 374 | 1,425.354 |
| Total | 2,099 | 6,197.034 |

Requirements account for 72.7% of summed model-call time. Common independently
detected semantic failures include dropped instance types (46 attribute
mismatches), subnet CIDRs (39), VPC CIDRs (38), unwanted bucket versioning (33),
missing clarification and unsupported requirements silently accepted. These
message counts can overlap within one case. Schema constraints target malformed
contracts; completeness and grounding require separate measurement.

The launcher's elapsed time was 3,502.119 seconds (about 58 minutes), including
worker model loading/evaluation. Summed case latency was 6,411.428 seconds across
both GPUs; it is not the notebook's elapsed time.

## Reproduction and evidence

- Model: `Qwen/Qwen2.5-3B-Instruct`, revision
  `aa8e72537993ba99e69dfaafa59ed015b17504d1`, FP16, greedy, 512 output tokens.
- Two Tesla T4 GPUs, one worker/model copy per GPU; Python 3.13.16,
  torch 2.11.0+cu130, Transformers 4.51.3, Accelerate 1.6.0, python-hcl2 8.2.0.
- Per-case limits: 8 model calls, 4 tool calls, 120 seconds; no MCP tools enabled.
- Corpus SHA-256: `3e7267fb153cd19b2c6418874eb004f06b5baf2b45c4f707007138a9e05557be`.
- Engine ZIP SHA-256: `0d3f31e6da950d78cf818e9ac86bb9bca374743ec9bb5194fdb42877190c62f4`.
- [Full case grades](full.json), [environment and aggregate comparison](comparison.json),
  [source/selection provenance](provenance.json), [model completions](model-calls.jsonl),
  [validation diagnostics](schema-errors.jsonl).

Original HCL, per-case artifacts and raw OTLP batches remain in
`.iac-agent/kaggle-system1000-langsmith-20261213/results/` and its downloaded
`results.zip`. Trace IDs and model-call counts can be checked against LangSmith
using the synchronization command in the [experiment guide](../../README.md).
The completed [cloud readback](langsmith.json) verifies 1,000 roots, 5,681 total
spans and 2,099 model calls, matching report trace IDs with no missing parents.
This notebook recorded original spans during inference and uploaded them after
completion. The separate [harness experiment](../../HARNESS.md) enables live relay.

The corpus is an internal synthetic regression suite. Expected labels stay in
the independent evaluator; fixture sanity checks pass separately and are not
counted as model quality. This experiment measures direct engine behavior with
catalog/HCL checks, without AWS deployment, Terraform CLI or security scanners.
