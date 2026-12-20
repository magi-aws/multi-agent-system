# AWS blueprint dataset lab

Goal: source-backed `request → blueprint → implementation plan → IaC` data,
then model selection, then LoRA comparison. The current code implements source
collection, the first blueprint contract and candidate labelling/review. It is
not yet a completed training corpus or a selected/trained model.

Source collection and model jobs run on Kaggle, or on the user's Codex-enabled
VM as authorized on 2026-12-20. Source moves through a dedicated Git branch;
data artifacts return to this local machine for private Kaggle upload using
local credentials. Local commands below prepare allowlisted inputs or run
parser/contract tests; they do not run model inference. Older notebook runners
retain their Kaggle runtime guards; a VM runner must use an explicit VM profile.

For delegation to coding agents, use the
[dataset handoff](../../docs/data/dataset-agent-handoff-v1.md), with separate
[builder](../../docs/data/dataset-builder-task-v1.md) and
[verifier](../../docs/data/dataset-verifier-task-v1.md) tasks. The
[40-check specification](dataset-quality-checklist-v1.json) defines required
evidence and release gates; it is not proof those checks have already passed.

## Kaggle assets

- [Readable preview: CSV and aligned input/blueprint/code folders](https://www.kaggle.com/datasets/phanmnhtn/magi-aws-blueprint-preview-20261220)
- [Three-model comparison: three task directions and predicted-blueprint pipeline](https://www.kaggle.com/code/phanmnhtn/magi-aws-blueprint-model-preview-20261220)
- [Source collector](https://www.kaggle.com/code/phanmnhtn/magi-aws-blueprint-sources-20261219)
- [Source tools, private dataset](https://www.kaggle.com/datasets/phanmnhtn/magi-aws-blueprint-tools-20261219)
- [DeepSeek label/review notebook](https://www.kaggle.com/code/phanmnhtn/magi-aws-blueprint-dataset-20261219)
- [Label input, private dataset](https://www.kaggle.com/datasets/phanmnhtn/magi-aws-blueprint-label-input-20261219)

The published preview contains eight curated, agent-reviewed records, with a
second content-bound review applied on Kaggle. Five ready cases have native
checked references; three blocked cases deliberately have no target code. The
downloaded publication was checked against its 50-file content manifest. It
covers only two architecture families (VPC/S3), and is neither training-ready
nor sufficient for final model selection.

The comparison notebook runs `compare_tasks.py`: requirements → blueprint,
requirements → code directly, gold blueprint → code, and the diagnostic
requirements → actual predicted blueprint → code pipeline. The pipeline never
substitutes a gold blueprint. Three pinned models and two prompt variants run
in one GPU version. Cases 0001/0002 are few-shot examples and excluded from
scoring in both variants; the remaining six cases yield at most 144 scored
rows. Positive code-generation scoring currently covers S3 only. This scope
must be reported with the results. CSV, raw outputs and a static HTML table
are saved together, including failures. No model is selected or trained by
this development preview.

For the full corpus, the primary annotation input is the original requirement
plus its reference code. The requirement remains authoritative; reference
implementation defaults are not automatically user facts. The student sees
reference code only when the user actually attached it. Original-pair
mismatches require repair or quarantine. The composed-label workflow below is
a separate synthetic augmentation branch for code-only sources.

The second collection run produced 16 Terraform and 16 CloudFormation seeds.
These are source files, not 32 accepted supervised labels. Source hashes,
revisions, fragment/template scope and licensing declarations accompany each
seed. Terraform fragments are not silently described as complete projects.

The expanded collection on 2026-12-20 produced 78 seeds: 64 Terraform pairs
retaining their upstream request, plus 14 code-only CloudFormation templates.
They span 65 source repositories and 68 graph shapes, which is not proof of
68 independent architecture families. A separate Kaggle CPU inventory exports
CSV/input/code folders and flags unrepresented context in 35 sources. None of
these 78 seeds is counted as an accepted blueprint label. Upstream requests
can themselves be synthetic. Evidence is preserved under
`eval/results/2026-12-20-blueprint-expanded-sources-v1`.

The first direct-teacher pilot finished on Kaggle: 1/16 outputs passed structural
checks and subsequent machine review. Fourteen failures used invalid evidence
path notation and one ended in an assistant turn. An unsupported source also
entered that old pilot because filtering happened after job construction. Raw
evidence is preserved under `eval/results/2026-12-19-blueprint-label-pilot-v1`.
These results do not establish a usable training dataset.

The replacement constructs the desired blueprint before a language model writes
the conversation and exact fact quotations. Filtering and scenario feasibility
now run before paid calls. The next bounded cohort combines 16 eligible external
source files with 16 authored projects/templates: eight architectures represented
in both Terraform HCL and CloudFormation. Authored data is labelled synthetic,
and paired formats share a family. Remaining external sources and rejections are
listed in the cohort manifest rather than silently counted as accepted data.

Native preflight version 2 completed on Kaggle on 2026-12-20. All 16 authored
complete projects/templates passed. Across 48 fixture/scenario checks, 36 passed
and 12 were withheld: two external fragments lack referenced resources, and ten
authored edit scenarios have no supported scalar edit. No native check failed
among the executed projects. This run made zero LLM calls and generated zero
conversation labels; deployment was not run. Logs, exact source snapshot and
hashes are preserved in `eval/results/2026-12-20-blueprint-native-preflight-v2`.

The composed-label notebook was saved as **version 6**, without execution.
It plans 52 pilot cases and, if gates pass, 412 corpus cases before review.
These are planned counts, not accepted-label counts. The web-editor Secrets
grant and **Save Version → Save & Run All** are needed to execute this version.

## Responsibilities

`blueprint_data.py` provides a versioned graph contract, exact source quotation
checks, observed/desired separation, readiness checks and read-only HCL/CFN
parsing. Resource mapping is a pilot subset; unsupported code is rejected, not
silently removed. Unresolved backend expressions retain their source language.

`collect.py` streams a bounded part of pinned Terraform data and collects pinned
CloudFormation examples. IaC-Eval/Multi-IaC-Eval code is used only for exclusions,
not as training seeds. Parsed fingerprints and source filenames detect some
overlap, not all semantic near-duplicates. Template JSON/YAML duplicates are
removed; graph shapes and source metadata support subsequent split checks.

`label.py` constructs synthetic Vietnamese/English examples with DeepSeek and
validates message shape, exact file preservation, quotation sources and scenario
readiness. Structurally valid outputs remain pending semantic review. The new
composer is bounded to 4,096 output tokens per call. `supervision.py` constructs
seven scenarios, including missing region or output format, user corrections,
unresolved conflicts, source edits, and unapproved assistant suggestions.

`bridge.py` binds the same authored resource graph to native Terraform HCL and
CloudFormation. Parameter references, resource dependencies, S3 auxiliary
resources and RDS snapshot/password settings are explicit. This is a bounded
mapping subset, not a universal lossless IaC translator.

`run_pipeline.py` first runs a small composition/review pilot and only expands
if structural and semantic acceptance gates pass. The job allows at most 504
logical calls per model role, including the pilot; unsupported edit scenarios
are skipped before API calls. It does not select or train a student model.

`native_validate.py` runs Terraform formatting/init/validate and cfn-lint on
Kaggle CPU. [Terraform validation](https://docs.hashicorp.com/terraform/cli/commands/validate)
checks syntax/internal consistency rather than remote AWS behavior. cfn-lint is
pinned to [1.64.0](https://pypi.org/project/cfn-lint/1.64.0/). Failed native targets
are withheld from generation views. `audit.py` checks every resulting candidate,
writes case-level evidence and retains candidate task views. Final semantic,
family-overlap and tokenizer audits are still required before split freezing.

`recheck.py` is an additional final-review tool, separate from the already saved
version 6. It verifies the exact construction snapshot and rebuilds every fixed
blueprint, checks all planned fact quotations, attached files and conversation
roles. It also flags backend configuration, variable/parameter defaults,
CloudFormation policies and other source context absent from the prototype IR.
Native validation alone cannot approve such generation references: a source
template can parse successfully while introducing behavior the user never saw.
The full review must withhold those generation views until the context is
explicitly represented. This recheck does not approve semantic meaning, freeze
splits or mark records ready for training.

The source-context audit also ran on Kaggle CPU (version 2). It flagged 11/32
source fixtures for further context review, including ten that passed native
static validation. These are conservative flags, not eleven proved incorrect
conversation labels: some extra fields are metadata or outputs; others contain
backend/default settings, deletion policies or CloudFormation init behavior.
The case-level report and exact input/tool snapshot are preserved under
`eval/results/2026-12-20-blueprint-source-context-v2`. Explicitly adopted visible
baseline files are treated separately because their existing context is user
input. This audit made zero model calls and did not complete the dataset review.

The final review includes a second check of every retained record and task view
after repairs, as requested on 2026-12-20. Content hashes, semantic intent, native
checks and source-grouped split overlap must all be inspected before freezing
the dataset or starting model benchmarking.

`review.py` records a second model's semantic check. Rejections, malformed reviews
and API failures remain quarantined. Machine review is fallible and is not an
independent human annotation or evidence of deployability.

Prompt files are versioned under `prompts/`. Original source/grant materials and
raw calls are preserved. Credentials and request headers are never written into
the uploaded input bundles or recorded API payloads.

## Prepare and verify

From `multi-agent-system`:

```bash
.venv/bin/python -m unittest tests.test_blueprint_dataset
.venv/bin/python experiments/blueprint-dataset/prepare.py \
  --stage collect --per-format 16 --output .iac-agent/UNIQUE-collection
```

Upload the generated dataset privately, wait for upload completion, then push
its kernel. When source collection is terminal, download its output to a fresh
directory and prepare labels:

```bash
.venv/bin/python experiments/blueprint-dataset/prepare.py \
  --stage label --pipeline --seeds PATH_TO_CODE_SEEDS --output .iac-agent/UNIQUE-labels
```

The label input includes a bounded code ZIP with per-file hashes and a hash of
`seeds.jsonl`. The notebook pins the input-manifest hash and verifies these before
execution; it also handles
Kaggle's automatic ZIP expansion. No `.env`, local credentials, Git metadata,
database or unrelated project sources are uploaded.

Preparation also creates `native-kernel/`, a separate private CPU preflight
notebook. It validates code fixtures without Secrets access or LLM requests.
The `kernel/` notebook requires the web-editor Secrets grant for DeepSeek.
Corpus output is preserved in one ZIP, including raw calls, quarantines,
case-level audits, source snapshots, provenance and native-check logs.

## Kaggle Secrets limitation

Actual CLI runs of the label notebook reported `deepseek_secret_available=false`
before any DeepSeek request. The user verified `true` in the interactive editor.
The installed CLI's save request has no attached-secret field; the related
[Kaggle feature request](https://github.com/Kaggle/kaggle-cli/issues/582) is open.
Saving/running through the web editor with the secret selected is the supported
path for the current lab. Do not keep retrying a CLI push expecting the editor's
secret grant to transfer, and do not upload the key as dataset content.

After the prepared code is saved, enable `DEEPSEEK_API_KEY` for this notebook and
use **Save Version → Save & Run All** in Kaggle. This is a platform step, not a
request to paste a credential into chat or source code. Persisted kernel output
can then be retrieved by the CLI for audit and published to a private data asset.

## Remaining gates

1. Expand independent source projects and annotate original requirement/code
   pairs. Native fixture preflight has completed; a replacement composer pilot
   remains pending for the separate augmentation branch.
2. Finish the entire dataset review, repair/filter failures, inspect every final
   row and its available planning/generation references. Machine acceptance is
   not human gold; static validation is not evidence of deployment.
3. Only after that review, freeze train/validation/test at source/template/architecture family level.
   Preserve licensing/attribution and independent evaluation exclusions.
   Keep the two preview-exposed families in development data.
4. Compare model/prompt/agent layouts on the frozen tasks before choosing the
   base and which roles need separate adapters.
5. Train LoRA on Kaggle, compare with the same base and decoder, and report real
   task quality, false-ready, latency and native code validation.

See [the role/dataset plan](../../docs/data/blueprint-lora-plan-v1.md). This lab
does not enable new production behavior in the app or engine.
