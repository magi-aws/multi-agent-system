# Requirement-understanding redesign

This experiment replaces the extraction stage while keeping Qwen2.5-3B-Instruct,
the model revision, greedy decoding, 512 output tokens, the downstream Planner /
Writer / catalog checks, and 8-call / 4-tool / 120-second case budgets fixed.
The production module is `iac_agent/intake.py`; `Workflow(intake_mode=...)` or
`IAC_INTAKE_MODE` selects an implementation. The compatibility default is `legacy`.

## Methods and controls

| Variant | Change |
| --- | --- |
| `baseline` | Legacy extraction and unconstrained decoding |
| `lmfe` | Legacy extraction with schema constraints, the previous structural control |
| `intake_concise` | Short extraction prompt without concrete example values; schema constrained |
| `intake_evidence` | Each field needs an exact user quote; literal values and missing explicit fields are checked; one repair with specific diagnostics |
| `intake_hybrid` | Model extracts five semantic fields with quotes; code independently preserves explicit literals, answer precedence, negation/versioning/access and definite unsupported requirements |

Hybrid gives the model a smaller task: requested workloads, access, versioning,
and remaining unsupported requirements. Region, CIDRs, instance type, AMI, bucket
name and counts come from user text/ordered answers and cannot be invented or
overwritten by model output. The model's schema forbids emitting those literal
fields. Definite positive out-of-scope requirements can bypass inference. This
reduces dependence on the model; a gain must not be described as the model itself
becoming smarter. The rule reader has bounded language coverage and is not a
general natural-language parser.

The evidence variant can fail closed when its repair still cannot establish
grounding. Those are task failures, included in the score; conservatism is not
counted as correctness. An exact quote alone does not establish semantic support,
which is one reason for testing the hybrid separately.

None of the new methods calls `catalog.fixture_intake`, loads evaluation data,
uses case IDs in decisions or reads hidden expected labels. Tests patch the
fixture parser to raise on the new paths. Domain rules are independent code;
they still need testing beyond this synthetic catalog.

## Data and selection protocol

`make_intake_sets.py` freezes two disjoint sets before GPU evaluation:

- Development: 54 cases — the previous 30-case pilot and 24 newly authored
  requirements covering literal preservation, negation, unknown values, conflicting
  access, changed answers and unsupported requirements.
- Holdout: 90 cases — 60 disjoint corpus cases and 30 separately authored
  paraphrases. It is internal synthetic validation, not an external benchmark.

The new cases' expected outputs are authored directly; the fixture parser does
not generate them. Because novel phrasing can fail the old demo fixture, custom
sets retain its report as a diagnostic but do not require a perfect fixture score
before loading the model. Existing default pilot/full-corpus builds keep that
fixture gate enabled. HCL/status/question checks remain independent of the agent.

Run all five methods on development. A candidate should improve overall pass
count, preserve or improve correct generations, and not increase false successes
relative to baseline. Among qualifying methods, rank by total passes, fewer false
successes, correct generations, then latency/calls. Validate the selected method
against baseline on the frozen holdout, then evaluate the selected implementation
on the 1,000-case corpus if quota allows. Report each dataset separately; do not
compare scores with different case mixtures as if they were paired.

False success means the engine returns `SUCCEEDED` while the independent grade
fails. Report successful generations separately from correct refusals and
model-free inspections. `actual_model_calling_cases` records cases that actually
called the model, including the hybrid's deterministic fast paths.

## Reproduce

```bash
.venv/bin/python experiments/kaggle-local-model/make_intake_sets.py
.venv/bin/python -m unittest tests.test_intake tests.test_kaggle_experiment -v
.venv/bin/python experiments/kaggle-local-model/prepare.py \
  --owner YOUR_KAGGLE_USERNAME --slug magi-aws-intake-dev-UNIQUE \
  --cases-file eval/intake-dev.json --shards 2 --modes full --trace-stream \
  --harnesses baseline lmfe intake_concise intake_evidence intake_hybrid \
  --max-seconds 3600 --output .iac-agent/intake-dev-NEW
.venv/bin/kaggle datasets create -p .iac-agent/intake-dev-NEW/dataset --keep-tabular
.venv/bin/kaggle kernels push -p .iac-agent/intake-dev-NEW/kernel \
  --accelerator NvidiaTeslaT4 --timeout 4500
.venv/bin/python experiments/kaggle-local-model/stream.py \
  --kernel YOUR_KAGGLE_USERNAME/magi-aws-intake-dev-UNIQUE \
  --output .iac-agent/intake-dev-NEW/stream --langsmith-env .env.compose
```

Use `--cases-file eval/intake-holdout.json` with the selected variants for holdout.
For a full-corpus run, omit `--cases-file` and pass `--selection all`.
Download `results.zip` and compare with `compare_harness.py`; root reports and
`intake-decisions.jsonl` retain actual facts/unsupported requirements. Model spans
and `requirements.extract` expose prompts, quotes, repairs and deterministic
routes through the live relay. Credentials remain on the host.

The development notebook's first startup failed before model inference because
`runpy.run_path` does not add the helper directory to `sys.path`. The launcher now
adds its own directory explicitly; an isolated-interpreter test reproduces that
Kaggle launch path. No model results from the failed startup enter the comparison.

## Paired model-routing run

To measure a smaller model only in requirements and clarification, pass
`--model Qwen/Qwen2.5-3B-Instruct --intake-model Qwen/Qwen2.5-0.5B-Instruct` with
the same frozen development cases and `--modes full`. The launcher runs the 3B
control first, then the routed workflow on the same two T4 shards. It records the
resolved model revisions, per-role calls, elapsed model time, and token counts.
`routing-comparison.json` matches outcomes by case ID and lists any pass/fail flips.
The small model is loaded alongside the 3B model on each shard so the run also
checks whether the pair fits in the Kaggle GPU memory. This is a local model
evaluation only; it does not call AWS or apply Terraform.

## Tests and operational behavior

Tests cover literal preservation, latest-answer precedence (including revoked
region choices), missing values, count/instance/name parsing, positive versus
negated unsupported requirements, exact quote validation and targeted repair,
no fixture-oracle calls, mode validation, and checkpoint compatibility. Legacy
checkpoints retain their signature; redesigned modes include their mode so a
resume cannot silently change extraction configuration.

Scope and readiness still follow the existing catalog. This work does not add
support for RDS, public S3, NAT, custom KMS, lifecycle or HA guarantees. No AWS
deployment or Terraform CLI/scanner check is performed by the Kaggle experiment.
