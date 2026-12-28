# Prompt and few-shot pilot — 2026-12-18

For Qwen2.5-3B-Instruct, retaining the existing extraction instruction and adding
eight separately authored user/assistant demonstrations improved the measured
catalog pipeline on both development and the frozen holdout. Rewriting the
instruction was substantially worse. All compared runs use the same pinned
model revision, greedy FP16 inference, 512 output tokens, 4,096 context cap,
downstream prompts, catalog validation and per-case budgets.

This is a **single-run internal synthetic pilot**. It does not satisfy the
subsequent broader benchmark's three-repeat requirement. It evaluates engine
catalog extraction, not the app's conversational understanding stage.

## Development: 54 paired cases

| Method | Passed | Correct generation / 20 | Incorrect SUCCEEDED |
| --- | ---: | ---: | ---: |
| Existing prompt, unconstrained | 24 | 11 | 10 |
| Existing prompt + LMFE | 27 | 11 | 10 |
| Revised instruction + LMFE | 19 | 0 | 1 |
| Revised instruction + eight demonstrations + LMFE | 31 | 10 | 4 |
| Existing prompt + the same eight demonstrations + LMFE | **32** | **13** | **7** |

The first four methods ran in one [private notebook](https://www.kaggle.com/code/phanmnhtn/magi-aws-prompt-ab-dev-20261218).
The follow-up compares the last method against LMFE in a second
[private notebook](https://www.kaggle.com/code/phanmnhtn/magi-aws-legacy-fewshot-20261218).
Its LMFE control reproduces 27/54, 11 correct generations and ten false successes.
The candidate improves all three selection criteria, so it qualifies on development.

The eight demonstrations were fixed before the first notebook, and reused
unchanged in the follow-up. The follow-up method was declared before reading
holdout results. Both disjoint partitions ran in one GPU session to avoid a
second weight download; their reports are separated by the predeclared IDs.
No prompt was revised from holdout outcomes.

## Frozen holdout: 90 paired cases

| Metric | Existing prompt + LMFE | Existing prompt + few-shot + LMFE |
| --- | ---: | ---: |
| Overall passed | 53/90 (58.9%) | **68/90 (75.6%)** |
| Correct generation | 16/36 | **23/36** |
| Correct clarification | 14/20 | **16/20** |
| Correct refusal | 17/28 | **23/28** |
| Inspection, no model | 6/6 | 6/6 |
| Model-case passes | 47/84 | **62/84** |
| Incorrect SUCCEEDED | 12 | **3** |
| Model calls | 163 | 160 |
| Sum of case latency, seconds | 786.176 | 626.461 |

The observed overall gain is 15 cases, or 16.7 percentage points. Correct
generation rises by seven cases while false successes fall by nine. Timing is
from one fixed-order run and is not a general throughput claim. Six inspection
cases do not call the model and are reported separately.

## What changed and what did not work

All requests already use the tokenizer's native `apply_chat_template` with
`add_generation_prompt=True`, as shown in the
[Qwen model card](https://huggingface.co/Qwen/Qwen2.5-3B-Instruct).
The improvement is from task demonstrations, not installing a missing chat
template or an additional prompting framework.

The examples teach omission of unknown region/defaults, literal preservation,
scope limits, negation, latest-answer precedence and resource mentions that are
only documentation context. They are ordinary user/assistant pairs, followed
by the actual final user request. They contain no evaluation case identifiers
or gold labels and are not retrieved from the evaluation sets.

The revised instruction alone frequently classified sentences about business
purpose or staff training as unsupported infrastructure requirements. Its
schema-valid refusals therefore reduced false successes while also destroying
generation accuracy. Adding demonstrations helped that instruction, but it
still regressed one generation against the control and failed the fixed
selection rule. Keeping the original instruction avoided that regression.

False successes remain: three on holdout. A better pilot score does not prove
complete requirements grounding, open-ended AWS architecture understanding,
security-scanner success or deployability. No Terraform CLI, Checkov, Trivy,
LocalStack or AWS apply result is included here. The application default has
not been changed by this experiment.

## Evidence and reproduction

- [First development comparison](development-first-comparison.json).
- [Follow-up development comparison](development-followup-comparison.json).
- [Holdout comparison](holdout-comparison.json).
- [Development selection and holdout conclusion](conclusion.json).
- `development-first/`, `development-followup/`, `holdout/`: independently
  graded per-case reports. `followup/model-calls.jsonl` retains actual messages,
  completions, token counts and timings. No hidden reasoning is recorded.
- Source/dataset/helper hashes and the exact frozen prompt helper are retained
  in `development-first/` and `followup/`.

Follow [PROMPTS.md](../../PROMPTS.md). For the chosen pilot method use
`--harnesses lmfe prompt_legacy_fewshot_lmfe`. Full source snapshots are private
Kaggle datasets; the recorded hashes identify the exact inputs. The subsequent
app-stage benchmark uses its own frozen 30-case dataset and must report its
results separately.
