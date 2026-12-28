# Instruction and few-shot prompt experiment

This experiment keeps Qwen2.5-3B-Instruct at revision
`aa8e72537993ba99e69dfaafa59ed015b17504d1`, greedy decoding, FP16, the 512-token
output limit, 4,096-token context cap, extraction schema, validators, downstream
Planner/Writer prompts, and the existing per-case budgets unchanged.

The runner already uses the model tokenizer's `apply_chat_template` with
`add_generation_prompt=True`, following the
[Qwen model card](https://huggingface.co/Qwen/Qwen2.5-3B-Instruct).
The experiment changes task instructions and examples, not Qwen's chat format.
No prompting framework or custom replacement for the tokenizer template is needed.

`prompting.py` owns the fixed extraction instruction and eight independently
authored input/output demonstrations. They cover missing values, literal copying,
unsupported requirements, negation, latest-answer precedence, EC2 access and
incidental resource mentions. Demonstrations are ordinary user/assistant turns;
the actual request is always the final user turn. No expected evaluation labels
or case identifiers enter a model call. Examples are not retrieved from either
evaluation set. Few-shot applies only to extraction, including its normal retry;
clarification, Planner and Writer calls keep their original messages.

The development run compares:

| Harness | Extraction instruction | Demonstrations | Schema decoding |
| --- | --- | --- | --- |
| `baseline` | Original | Original inline examples | Unconstrained |
| `lmfe` | Original | Original inline examples | LMFE |
| `prompt_instruction_lmfe` | Revised field/scope/precedence rules | None | LMFE |
| `prompt_fewshot_lmfe` | Same revised rules | Eight user/assistant pairs | LMFE |

Optional `prompt_instruction` and `prompt_fewshot` variants run without LMFE.
`prompt_legacy_fewshot_lmfe` keeps the original instruction and adds the same
eight demonstrations. The [completed pilot](results/prompt-ab-2026-12-18/README.md)
selects that method on development and confirms improvement on the frozen holdout.
Compare each new variant against its matching decoding control; compare the
two revised LMFE variants to isolate the effect of demonstrations.

Run all four methods on the frozen 54-case development set. A candidate must
increase overall passes against its matching control, preserve correct
generations, have no additional false successes, and have no unhandled errors.
Rank qualifying candidates by passes, fewer false successes, correct generations,
then case latency and model-call count. Freeze the selected prompt before running
it against controls on the disjoint 90-case holdout. Do not choose examples or
revise prompts based on holdout outcomes. These are internal synthetic tests,
not evidence of general natural-language or deployment accuracy.

The source/helper hashes cover the complete prompts and demonstrations. Each
model-call record retains actual messages, generated text and token counts;
`environment.json` records the tokenizer template hash and prompt-helper hash.
Summed case latency is not notebook duration; fixed variant order, warm-up and
the shared GPU environment limit timing conclusions.

```bash
.venv/bin/python -m unittest tests.test_prompt_experiment tests.test_kaggle_experiment tests.test_intake_selection -v
.venv/bin/python experiments/kaggle-local-model/prepare.py \
  --owner YOUR_KAGGLE_USERNAME --slug magi-aws-prompt-ab-dev-UNIQUE \
  --cases-file eval/intake-dev.json --shards 2 --modes full \
  --harnesses baseline lmfe prompt_instruction_lmfe prompt_fewshot_lmfe \
  --max-seconds 1500 --output .iac-agent/prompt-ab-dev-NEW
.venv/bin/kaggle datasets create -p .iac-agent/prompt-ab-dev-NEW/dataset --keep-tabular
.venv/bin/kaggle kernels push -p .iac-agent/prompt-ab-dev-NEW/kernel \
  --accelerator NvidiaTeslaT4 --timeout 1800
# Download/extract results.zip as described in README.md, then:
.venv/bin/python experiments/kaggle-local-model/compare_prompt.py \
  --input .iac-agent/prompt-ab-dev-NEW/results \
  --output .iac-agent/prompt-ab-dev-NEW/prompt-comparison.json
```

For holdout, use `eval/intake-holdout.json`, baseline, LMFE and only the frozen
selected candidate. Pass `--holdout` to `compare_prompt.py` to label the report.
For a two-arm LMFE/candidate comparison, the report accepts LMFE as its control
without rerunning the unconstrained arm. A predeclared partition manifest and
`split_prompt.py` can score development/holdout separately from one fixed session.
The application default remains `legacy`; a completed experiment does not
automatically promote an experimental prompt.
