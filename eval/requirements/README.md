# Requirements stage evaluation v1

30 independently authored synthetic cases: ten clear, ten ambiguous, ten with
missing or conflicting information. They are not production conversation logs
or an external benchmark. Gold labels were reviewed and frozen before the first
comparative baseline run. Initial authoring drafts are retained with `draft-v0`
names; only `cases.json` is the scored dataset.

Every gold spec contains services, region, networking, compute, storage,
security, HA/DR, scale, budget and constraints. Unknown region is null; unknown
section fields are omitted. Assumptions are separate field/value/reason records
with `assumed=true`, never asserted user facts. Every factual evidence quote must
occur in an actual user message. Region aliases and quantities are normalized;
an exact quote alone does not establish the correctness of the assigned field.

`required_questions` declares the next blocking question target, rather than all
possibly useful questions. Several ambiguous cases require no question: a soft
cost preference or an informational question must not trigger unnecessary intake.
Conflicts have explicit competing values and quotes. Latest corrections and
revocations supersede the corresponding earlier decision.

Metrics are exact field/value precision, recall and F1; unsupported unmarked
fact rate; clarification precision/recall/F1; conflict F1; evidence coverage;
schema validity and precision of explicitly marked assumptions. Numeric 2 and
2.0 compare equal, booleans remain distinct, and list order is ignored. Free
text paraphrase equivalence is not judged by an LLM. This makes the score
reproducible but narrower than general semantic correctness.

Invalid schemas receive zero field/clarification/conflict scores. Their
hallucination rate is null, not a fabricated measured rate. Report hallucination
on valid outputs alongside schema failure rate. A perfect parser/schema score
does not imply every user requirement is understood.

Each configuration needs three independently sent trials per case. Mean and
sample standard deviation describe three replicate macro averages; `trial_std`
also shows variation across different cases. Cached records can resume the
same trial, but another replicate has a different cache key. Original request
latency remains recorded on cache reuse; cache I/O is not an inference speedup.

The baseline uses the exact app prompt snapshot, one model call and a fixed
projection of existing structured facts. Raw legacy output is retained. Its
free-text normalized request and free-text assumption strings are not interpreted
by another model to create extra scored facts. Consequently this comparison
measures structured contract coverage, not all meanings expressed anywhere in
the legacy response. The controlled benchmark uses temperature 0, non-thinking
mode and 1,024 output tokens; phase 0 separately measured actual app settings.

Terraform validate, Checkov, Trivy and LocalStack are separate downstream
measurements. Stage-only runs emit `NOT_RUN`, never inferred pass results.

```bash
.venv/bin/python -m pip install -r requirements-eval.txt
.venv/bin/python -m iac_agent.evaluation.requirements --check-dataset
.venv/bin/python -m unittest tests.test_requirements_evaluation tests.test_requirements_runtime -v
# This sends billable requests using the explicitly configured DeepSeek account:
.venv/bin/python -m iac_agent.evaluation.requirements_run \
  --env .env --model deepseek-flash --repeats 3 \
  --output eval/results/UNIQUE-baseline
# Independently re-grade saved raw predictions without a model call:
.venv/bin/python -m iac_agent.evaluation.requirements \
  --predictions eval/results/UNIQUE-baseline/predictions.jsonl \
  --output eval/results/UNIQUE-regrade
```

Use `--limit 10` for a deterministic screen interleaved across all three levels;
compare models on the same screen. Keep full-set and screening scores separate.
Use a new directory for every configuration. `--resume` accepts only an unchanged
dataset, prompt, adapter, grader and model configuration.
