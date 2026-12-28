# Harness A/B results — 2026-12-13

Completed private [Kaggle notebook](https://www.kaggle.com/code/phanmnhtn/magi-aws-harness-ab-local-20261213),
version 1. All three variants completed the same 30 cases, for 90 independently
graded executions. The baseline reproduces the earlier pilot's 14/30 score and
the same four false successes.

Actual cloned code: [LM Format Enforcer](https://github.com/noamgat/lm-format-enforcer),
MIT version 0.11.3, commit `48d4708f097846bff957c98986bc4f1561024c25`.
The third variant adds original MAGI checklist wording inspired by the
[Anthropic autonomous-coding example](https://github.com/anthropics/claude-quickstarts/tree/main/autonomous-coding).
It does not execute Claude Code or the Claude Agent SDK. See the
[protocol and source pins](../../HARNESS.md).

## Results

| Metric | Baseline | Schema constraints | Constraints + checklist |
| --- | ---: | ---: | ---: |
| Overall passed | 14/30 | 15/30 | 15/30 |
| Pass rate | 46.7% | 50.0% | 50.0% |
| Generate correctly | 6/12 | 6/12 | 3/12 |
| Clarify correctly | 3/6 | 3/6 | 4/6 |
| Reject correctly | 2/9 | 3/9 | 5/9 |
| Inspect, no model | 3/3 | 3/3 | 3/3 |
| Model-exercising cases passed | 11/27 | 12/27 | 12/27 |
| Incorrect `SUCCEEDED` cases | 4 | 4 | 5 |
| Terminal `MODEL_OUTPUT_INVALID` | 7 | 0 | 0 |
| Validation failures, including retries | 18 | 0 | 0 |
| Model calls | 64 | 56 | 49 |
| Input / output tokens | 32,655 / 4,423 | 27,078 / 3,747 | 28,819 / 3,937 |
| Sum of case latency, seconds | 192.220 | 262.136 | 275.927 |

Schema filtering removes observed contract failures and reduces model calls by
12.5%, but increases summed case latency by 36.4%. The checklist increases latency
by 43.5% relative to baseline. Building the cached tokenizer enforcer also costs
5.522–5.743 seconds per worker, excluded from case latency above. The whole
two-worker experiment takes 429.567 seconds, including model loading/setup.
These latency figures come from one fixed-order run and are not throughput claims.

The net pass-rate gain is one case, or 3.33 percentage points, on this development
sample. Schema constraints improve structural reliability here, with no observed
increase in generation accuracy. This is not evidence of a broad reasoning gain.
The checklist improves refusal/clarification counts while harming generation and
increasing false successes; it should remain an experimental ablation.

## What the agents actually produced

- `MAGI-000072`: all variants drop the explicitly requested `t3.medium` during
  intake, returning only region/workload/versioning. The downstream default
  `t3.micro` passes the engine's own checks but fails the independent grade.
- `MAGI-000504`: all variants drop explicit VPC `10.41.0.0/16` and subnet
  `10.41.1.0/24`. Valid schema does not preserve those requested values.
- `MAGI-000521`: baseline invents the forbidden key `versioning_enabled` on both
  attempts. Constraints block that key and the case passes. Its constrained intake
  still invents unrelated facts, so this passing grade does not establish complete
  grounding of every extracted field.
- `MAGI-000800`: baseline passes after a schema-repair retry. Both constrained
  variants return schema-valid extraction immediately but finish with
  `UNSUPPORTED_REQUIREMENT`; the independent evaluator records a regression.
- `MAGI-000333`: baseline and schema-only correctly reject public S3. The checklist
  drops the public requirement and publishes a private bucket, a false success.

Schema-only fixes `MAGI-000521` and `MAGI-000930`, while regressing `MAGI-000800`.
The checklist fixes six baseline failures but regresses five baseline passes.
[Paired comparison JSON](harness-comparison.json) lists every changed ID.

The next problem to address is preservation and grounding of user requirements:
explicit values and unsupported requirements need checks against the original
request/answers before defaults and publication. Adding a generic checklist alone
did not solve this. Production provider defaults have not been changed; enable
this adapter explicitly through the notebook's `--harnesses` option.

## Traces and verification

The host relay uploaded all 474 spans, including 90 case roots and 169 model calls.
Final archive synchronization uploaded **zero** additional spans: every recorded
batch had already been acknowledged by the relay. Cloud readback confirms the
original root trace IDs, exact model-call count and no missing parent IDs. See
[LangSmith verification](langsmith.json) and [relay progress](live-relay.log).
The relay log records successful uploads before later case-progress messages and
the final output archive. No telemetry credentials were placed on Kaggle.

Filter the LangSmith project by thread ID
`magi-aws-harness-ab-local-20261213`, then `mode` (`full`, `full_lmfe`,
`full_lmfe_checklist`) and case ID. The model spans contain the actual prompts,
context, structured decisions/completions and token counts. Selected cloud-read
examples are retained in `langsmith-examples.json`; these are observable outputs,
not hidden reasoning.

Validation completed: **143/143 engine tests passed**, including 12 experiment
tests. The real GPU notebook verifies the Transformers/enforcer integration.
The full test command was `.venv/bin/python -m unittest discover -s tests -v`;
HTTP tests require loopback sockets. CPU experiment dependencies are listed in
`../../requirements-test.txt`.

## Artifacts and limits

- [Baseline case grades](full.json), [schema-only grades](full_lmfe.json),
  [checklist grades](full_lmfe_checklist.json).
- [Aggregate environments and timings](comparison.json),
  [source/selection hashes](provenance.json),
  [actual model completions](model-calls.jsonl),
  [validation failures](schema-errors.jsonl).
- Model: pinned Qwen2.5-3B-Instruct revision, FP16, greedy, 512 output tokens,
  identical 8-call/4-tool/120-second case budgets, two Tesla T4 workers.
- Raw HCL and OTLP batches:
  `.iac-agent/kaggle-harness-ab-20261213-v2/results/` and its downloaded `results.zip`.

This is a 30-case internal synthetic development/regression set, including three
model-free inspection cases. It is not an independent holdout. The separate
[1,000-case result](../system1000-2026-12-13/README.md) evaluates baseline only;
the constrained variants have not been evaluated on all 1,000 cases. Validation
uses catalog/HCL checks without AWS deployment or Terraform CLI/scanners.
