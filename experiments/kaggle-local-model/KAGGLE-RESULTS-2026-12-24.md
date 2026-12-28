# Kaggle intake routing result

## Decision

Do not enable `Qwen2.5-0.5B-Instruct` as the requirements/intake model in the
current routing design. It reduced latency by stopping many requests at intake,
but it returned output that did not match the requirements schema and caused a
large quality regression. Keep the 3B model on the schema-bound intake path.

## Run

- Kaggle kernel: `phanmnhtn/magi-aws-intake-routing-20261224`
- Status: complete
- GPU: two Tesla T4 workers, one shard per worker
- Dataset: 54 internal synthetic, template-derived regression cases
- Control: `Qwen/Qwen2.5-3B-Instruct` for intake and generation
- Routed: `Qwen/Qwen2.5-0.5B-Instruct` for intake; 3B for design/generation
- Generation model revision: `aa8e72537993ba99e69dfaafa59ed015b17504d1`
- Decoding: greedy, maximum 512 new tokens

## Paired results

| Metric | 3B control | 0.5B intake + 3B generation |
| --- | ---: | ---: |
| Cases completed | 54 / 54 | 54 / 54 |
| Behavior pass rate | 24 / 54 (44.4%) | 4 / 54 (7.4%) |
| Model calls | 127 | 102 |
| Invalid model output errors | 11 | 48 |
| Median case time | 5.501 s | 3.324 s |
| Intake model calls | 85 | 98 |
| Generation model calls | 42 | 4 |

Across the 54 matched cases, 20 pass results regressed and none improved. The
shorter routed median is a fail-fast effect: most cases never reached design or
Terraform generation. The small model's JSON was syntactically valid in the
sampled failures, but did not follow the required schema, so the engine stopped
with `MODEL_OUTPUT_INVALID`.

## Scope

This measures model behavior on the bundled regression suite. It does not
measure AWS deployment, Terraform apply safety, production traffic, or monetary
inference cost. The control itself passed only 44.4% of this suite, so both
quality and coverage need improvement before treating the benchmark as a
production-readiness signal.

## Recommended next experiment

Keep the 3B model for requirements extraction and generation. If a small model
is still being considered, test it only for a narrow intent/clarification
classification step, with schema validation and a 3B fallback before any
requirements data enters the workflow. Compare the fallback design against the
same paired cases and report quality separately from latency.
