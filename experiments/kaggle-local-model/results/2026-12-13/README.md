# Kaggle pilot — 2026-12-13

The experiment completed on Kaggle: [private notebook, version 2](https://www.kaggle.com/code/phanmnhtn/magi-aws-local-model-pilot-20261213),
[private dataset, version 1](https://www.kaggle.com/datasets/phanmnhtn/magi-aws-local-model-pilot-20261213-data).
Version 1 stopped during input loading because Kaggle automatically expanded the
source ZIP. Version 2 reconstructs the exact ZIP after checking every source hash;
it completed both evaluation modes. Results below belong only to version 2.

## Configuration and scope

- Model: `Qwen/Qwen2.5-3B-Instruct`, revision `aa8e72537993ba99e69dfaafa59ed015b17504d1`.
- Kaggle allocated two Tesla T4 GPUs; the model used GPU 0, FP16, greedy decoding.
- Python 3.13.16, Torch 2.11.0+cu130, Transformers 4.51.3, Accelerate 1.6.0.
- Dataset: 30 fixed cases from the internal synthetic `eval/system-1000.json`;
  12 generation, 6 clarification, 9 refusal and 3 parser-only inspection cases.
  Each difficulty has ten cases. Seed: 20261213.
- Direct `iac_agent.Workflow` evaluation. The app's separate `iac_studio` request
  understanding/intake graph and conversational UI were not benchmarked.
- Catalog/HCL verification only. Pricing, MCP and tracing were disabled.
  No paid model APIs, Terraform plan/apply, AWS writes or training were performed.

Model loading took 46.147 seconds. Both evaluation modes together took 315.841
seconds after loading. Setup/download time is outside the per-case timings.

## Results

| Metric | full | catalog_fast |
| --- | ---: | ---: |
| Completed cases | 30/30 | 30/30 |
| Independent behavior checks passed | 14/30 (46.7%) | 14/30 (46.7%) |
| Generation cases passed | 6/12 | 6/12 |
| Clarification cases passed | 3/6 | 3/6 |
| Correct unsupported-scope refusals | 2/9 | 2/9 |
| Parser-only inspection passed | 3/3 | 3/3 |
| Passed excluding parser-only inspection | 11/27 (40.7%) | 11/27 (40.7%) |
| Model calls | 64 | 44 |
| Sum of case wall times | 181.907 s | 133.852 s |
| Median case time | 5.577 s | 3.536 s |
| Incorrect results with SUCCEEDED status | 4 | 4 |

Every case had the same status, failures and pass/fail result across modes.
`catalog_fast` reduced model calls by 31.25% and total case time by 26.42% in this
run. Full mode ran first, so this is a single-run observation with possible
warm-up/order effects, not a repeated latency benchmark.

The fixture sanity check passed 30/30 before loading the model. That result is
separate from model quality. All 108 model outputs were valid JSON and none hit
the output-token cap; JSON syntax was not the main problem in this pilot.

## Evidence for the requirements bottleneck

| Model stage, full mode | Calls | Seconds |
| --- | ---: | ---: |
| REQUIREMENTS: extraction and question wording | 44 | 136.336 |
| DESIGN: Planner | 10 | 7.036 |
| GENERATING: Writer | 10 | 38.333 |

Requirements consumed 75.03% of measured model-call time in full mode. There were
18 domain-schema validation failures per mode: 15 during requirement extraction
and 3 while rewording questions. Seven cases per mode ended with
`MODEL_OUTPUT_INVALID`. Other failures involved dropped or invented facts and
incorrect handling of unsupported requirements. Removing Planner/Writer model
calls did not fix those errors.

Actual examples, identical in both modes:

| Case | User requirement | Published result |
| --- | --- | --- |
| MAGI-000072 | Isolated EC2 `t3.medium` plus private S3/versioning | Intake omitted instance type; default `t3.micro` was rendered |
| MAGI-000504 | VPC `10.41.0.0/16`, subnet `10.41.1.0/24` | Intake omitted both CIDRs; default `10.42.0.0/16` and `10.42.0.0/20` were rendered |
| MAGI-000642 | Isolated EC2 with no selected region | Intake invented Singapore; generation succeeded instead of asking for region |
| MAGI-000676 | Private S3, retain 30 days then transition to Glacier | Intake omitted the unsupported lifecycle requirement; ordinary S3/versioning was published |

Schema examples include empty strings for inapplicable fields, invented keys such
as `versioning_enabled`, and `unsupported` items represented as objects instead of
strings. The pipeline's existing generic schema retry did not reliably repair
these outputs. Question wording sometimes included Russian text inside Vietnamese
answers; structural correctness alone would not detect that language error.

The existing DoD checker validates the frozen extracted spec. If intake drops or
invents a fact, a passing catalog report can still disagree with the original
request. Independent case assertions detected those four incorrect successes.

Priority for a follow-up intake change: require source evidence for facts, preserve
unsupported requirements explicitly, distinguish unspecified fields from defaults,
and validate retained intent before publishing. Evaluate such a change against
these unchanged cases plus a separate holdout. `catalog_fast` is useful for reducing
calls in the fixed catalog, but this pilot provides no accuracy improvement.

## Saved evidence

- [Comparison and environment](comparison.json), [provenance and file hashes](provenance.json).
- [Full results](full.json), [catalog_fast results](catalog_fast.json), [case table](cases.csv).
- [Model outputs and timing](model-calls.jsonl), [schema diagnostics](schema-errors.jsonl).
- [Fixture sanity check](fixture-baseline.json).
- Complete generated HCL, diagrams and reports were downloaded to
  `.iac-agent/kaggle-pilot-20261213-v2/output/results/artifacts/` in this checkout.

These are internal template-derived regression cases with a balanced pilot sample.
They do not establish external benchmark scores, general workload coverage,
Terraform deployability or the quality of the app's separate conversation intake.
