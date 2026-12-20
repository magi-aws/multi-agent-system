# Continue the saved D01 dataset batch

The user authorized continuing useful work, using VM Codex workers with high
reasoning whenever usage permits. The controller will submit this task only
after `account/rateLimits/read` explicitly reports `ordinaryUsageAllowed=true`.
This is one continuation, capped at 90 minutes. A quota error ends the run;
do not spin retries, switch credentials, consume earned resets, or notify owners.

Continue coordinator **01a293cf-94d3-7150-abd7-c030b413b921** in
`/home/ubuntu/magi-dataset-expansion`. The earlier run ended with a workspace
credit error, not completion. Reuse the saved work and existing thread state.
The original systemd time cap has expired; this continuation has its own cap.
The CLI resume command inherits subagents and must omit `--subagents`.

Read `docs/data/dataset-expansion-task-v2.md`, the builder/verifier handoffs,
the 40-check quality checklist, and the current D01 artifacts. Their release
gates remain in force. Dataset first, model comparison second, LoRA only after
model selection. Do not lower the target corpus or freeze a partial batch just
to report completion. Nothing is training-ready yet.

## Saved inputs and evidence

- Original source bank: `/home/ubuntu/magi-dataset-input/source-bank`, 78 sources,
  unchanged manifest SHA256
  `e791a9d6d338c2e7eceadad2d2cc9ea4ad6881a63425dc28c200e343f951e3f8`.
- F01 packet: `/home/ubuntu/magi-dataset-artifacts/review-20261220-b01/final-review-f01/paired-final-f01`.
  It has 116 reviewed candidates / 34 sources, 288 available task PASS,
  56 writer task PENDING, 4 N/A, zero fully accepted rows. Its 761 sealed files
  were independently checked locally and published privately to Kaggle v3.
  F01 and B01 snapshots must remain byte-identical.
- D01 output: `/home/ubuntu/magi-dataset-artifacts/expand-20261220-d01`.
  `work/a` has 32 intake candidates from 16 new TF sources, `work/b` another
  32 from 16 sources, and `work/cfn` has 24 inspection candidates from 12 CFN
  sources. There are **88 new IDs**, including **46 ready**, 18 blocked and
  24 inspection cases. They passed local structural/visible-evidence checks;
  semantic review is pending. Combined candidate inventory is 204 IDs.
- `work/writer/rows.jsonl` has **28 code/plan proposals** for 14 pre-existing
  source pairs. Its byte SHA256 is
  `6dfc12e20bf38974e2f11123cba9584de8869797ed194918c663f5de43e6a892`.
  Thirteen static-native PASS projects cover 26 rows. The remaining two Lambda
  proposals were originally withheld. They are not blocking user clarification.
- A controller subsequently sealed `work/first/writer` with the existing
  `paired/expansion.py writer` path. Manifest SHA256 is
  `6fa408bb066812ce594218f3c254d4b1e481986970feb1cd108490e6153107e4`.
  This immutable snapshot retains 26 targets and withholds the two Lambda
  targets. Reuse it; do not rerun a seal into an existing directory.
- Source code was checkpointed as Git commit
  `aff1c75224256eede62f943bda592a35864357fa`. Controller changes were merged
  additively, including native probe and usage guard. Do not reset/clean work.

## Work completed while model usage was unavailable

**R01:** `/home/ubuntu/magi-dataset-artifacts/source-rights-20261220-r01` contains
243 manifest-checked files for all 78 sources: 69 have matched code and pinned
upstream grant evidence (33 exact bytes, 36 line endings only); five differ
in content and four remain unresolved. This is evidence, not automatic training
clearance. Preserve citations, grant/NOTICE bytes and dataset attribution.
Do not label the nine unresolved/mismatched sources upstream-verified. Keep
their cases explicitly ineligible or repair provenance with concrete evidence.

**N01:** `/home/ubuntu/magi-dataset-artifacts/native-archive-20261220-n01/proof.json`
records static `fmt`, `init -backend=false`, and `validate -json` PASS for the
two exact Lambda proposals `tf-ac0310047d82f8b8-en/vi`. Code SHA256 is
`b19a5f353ecff8f67899b8c4285affce45afc00c100122aac2263c0d206e5d01`.
Pinned Terraform 1.17.2, AWS provider 6.36.0 and Archive 2.7.1 were used.
Official archive ZIP/checksum document, binary hashes, command exit/output
hashes and exact input bytes are in the proof. No `lambda.js` was supplied or
generated; no application ZIP, plan, apply or deployment ran. The caller-owned
asset contract and runtime/handler availability remain explicit. Retain user
runtime `nodejs16.x`; do not silently modernize a quoted requirement.

The N01 proof is **not** the old AWS-only `native_binding` profile. If integrating
it, introduce a versioned proof binding and new revision with exact project,
blueprint facts, student inputs, plan, script/tool pins and evidence references.
Never mutate the old sealed writer rows or pass the new proof off as the old
context. Semantic approval still requires review. A declared file asset can be
an external packaging input without inventing its contents or marking the user
requirement incomplete.

## Next actions

1. Inspect existing reviewer output and thread states; reuse any completed work.
   Close inactive prior workers only if needed for the three-worker limit.
   Previous children include:
   alpha `01a293d0-47f6-76c2-86ea-ab08fed5b468`,
   beta `01a293d0-6c40-79c2-8119-b48e61cb1a46`,
   writer `01a293d0-9471-7ba1-a926-2136fb5fb5a4`, and reviewer
   `01a293d6-84e8-7ea2-b64e-339beead2e60`.
2. Delegate disjoint semantic review of all 88 new intake records and all 28
   writer candidates. Review actual conversation/code/blueprint/plan bytes;
   source-bank code is privileged teacher context unless user-attached.
   Confirm VI translations, correction scope, grounding, no invented defaults,
   parameter/region/alias/collection bindings, preservation and extra changes.
   Record each applicable task view. The three aggregate booleans currently in
   `d01_review.py` do not constitute all 28 per-record or 40 total checklist
   checks. Use explicit evidence or pending/fail, never default-PASS.
3. Repair into new snapshots, then assign a fresh reviewer/context that did not
   create the repaired labels. All retained final task views need this double
   check. A reused same-context self-review is not independent evidence.
4. Add missing code targets for genuinely ready cases, including the 46 new
   ready intake rows, with native proof plus full semantic behavior review.
   Keep inspect cases inspection-only; blocked cases must ask real questions
   and must not emit ready code. Partial ready cases remain writer-withheld.
   Preserve historical literals and disclose native/runtime limitations.
5. Audit grouping, source eligibility and benchmark decontamination. The D01
   near-duplicate report has 1,677 programs without shape coverage; that is a
   gap, not proof of independence. EN/VI/paraphrases/variants/derived code stay
   in their source group. Do not count them as independent samples. Parser
   coverage beyond the current 16 canonical types needs a versioned helper/type
   policy; do not silently drop route tables, associations or helper state.
6. Export readable CSV plus folders mapping each ID to input, blueprint, plan,
   code, review, native and provenance evidence. Keep final reviewed vs pending
   status visible. Summarize actual gate failures and counts; do not conflate
   valid JSON/Terraform with accepted training targets.

Write progress and a final checkpoint even if partial or usage runs out. Source
changes must be committed on the VM Git branch. Data/proofs go only under the
artifact root, never Git. Root has local Kaggle credentials and will retrieve,
verify and publish the artifacts; do not request or copy those credentials.
No AWS plan/apply/deploy, GPU/model download, fine-tuning or formal benchmark
is part of this continuation. Report concrete file paths, manifests, repairs,
remaining pending checks and source commit. Never claim full goal completion.
