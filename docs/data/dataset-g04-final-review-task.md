# G04: final-check the 32 existing pilot records, then advance coverage

Continue coordinator thread `01a293cf-94d3-7150-abd7-c030b413b921` in
`/home/ubuntu/magi-dataset-expansion`. The user authorizes high reasoning,
at most three concurrent workers, VM/Kaggle generation and safe static checks,
source exchange through Git, and private Kaggle publication by the controller.
This job waits for explicit ordinary usage permission and reserves at most one
model launch. Do not rotate logins, spend reset credits, contact a workspace
owner or automatically retry a failed model turn. Checkpoint before quota stops.

The previous G03 wait stopped during VM shutdown on 2026-12-21 at 08:51:54 UTC.
It never resumed a model. After reboot its transient unit and PID were absent;
the stale WAITING_USAGE file was not evidence of a live job. G04 uses a persistent
service, a fixed deadline, a process lock and a pre-launch reservation. Boot
recovery may continue an unspent wait, never repeat a recorded launch attempt.

## Exact existing pilot snapshots and initial review

Do not regenerate or overwrite these snapshots:

- `work/g02_first/dialog`: 16 blocked Terraform EN/VI records, manifest
  `3c74848aee4ab52de150ebfe67e1232fee2ad3a942589140e5c1581d08a83644`.
- `work/g02_first/positive`: 16 ready CloudFormation EN/VI records, manifest
  `6286ab4bf3374ed052ef8136f2c3724cc7c26a421a3ba7be2350342c35431135`.
- Existing positive proofs are under `work/g02_first/positive-proofs`.
  The eight projects passed pinned static lint. Controller separately repeated
  and verified the complete contexts under `work/controller_pilot_precheck`.
  Reuse valid existing proofs only when project, student, blueprint, plan and
  runner/package/interpreter contexts match. Repairs need appropriate new proofs.
- The controller read all 32 language variants and all three serialized views,
  then authored an independent initial semantic review: 32 case PASS, 96 task
  view PASS, 368 applicable semantic-check PASS and 48 code-check N/A on blocked
  records. Source/global/group gates remain pending. This is not final approval.
- Initial decisions are hash-bound in `work/decisions/g02_first/dialog.jsonl`,
  `dialog.semantic.jsonl`, `positive.jsonl` and `positive.semantic.jsonl`.
  Reviewer is `controller_root_initial`; actual controller context is
  `01a28994-4bef-7f41-8528-b286b4094de3`. The nested reviewer_runtime records the
  source of that identity and known G02 VM thread IDs. Exact creator-role/thread
  mapping was not established by the filtered CLI event stream; do not invent it.
- Detailed controller evidence is delivered separately under
  `/home/ubuntu/magi-dataset-artifacts/controller-first-review-20261221-g04`.
  Native checks and structural assertions were not used to manufacture verdicts.

Prioritize these actions within this bounded continuation:

1. Verify both first manifests, initial decisions and their exact record/view
   bindings. Use the existing `g02_pilot.final(name, pin)` flow to create final
   snapshots. If first review requires no repair, identical payload hashes are
   valid; do not introduce edits merely to create a new revision. Preserve all
   original snapshots and controller decisions.
2. Spawn fresh final reviewer contexts different from the creators and the
   controller initial reviewer. Each reviews every retained record and every
   applicable task view. Supply input/blueprint/code/plan/native context and the
   checklist; require their own fact-specific reasons. They must not infer PASS
   from the controller verdict or reuse its rationale as their review. Persist
   actual runtime IDs from spawn events with snapshot hashes. Use `submit_final`
   with explicit model/runtime metadata where known; do not claim unreported
   model revisions. All 13 semantic checks need decisions; blocked writer views
   need exact questions and empty files, not missing coverage.
3. If a final reviewer finds an issue, repair in a new snapshot, rebind affected
   native evidence and obtain a different-context check of repaired content.
   Do not silently change a student request to fit a flawed target. No wholesale
   PASS filling or reuse of another context's verdicts. With complete real
   decisions, export sealed dialog/positive supplements via `g02_export` and
   the relevant tests. Keep source/eligibility/training flags conservative.
4. Read `dataset-i01-controller-followup.md`. Within the existing 96-candidate
   pilot cap, add meaningful CloudFormation blocked conversations and complete
   Terraform positives after the current 32 are checked. The current published
   corpus has no CloudFormation clarification cases; avoid a format/readiness
   shortcut. Include partial follow-ups, unresolved mandatory conflicts,
   corrections to only one field and unaccepted assistant proposals. Author,
   independently review, repair and final-check each retained view. Descendants
   and translations do not add independent groups.
5. Advance the source/group/coverage blockers with actual evidence. I01 covers
   all 153 pinned IaCGen references; 146 parsed and seven have reproduced syntax/
   duplicate-key ambiguities. 348 leads across 18 source lineages remain. Keep
   the five earlier CFN exclusions, two TF quarantines, seven unresolved grants
   and other semantic/project holds. No full template match is not independence.
   Do not repair an evaluation oracle silently or claim live deployability.

Use the persistent interpreter `/home/ubuntu/magi-dataset-tools/python-v1/bin/python`.
The service verifies persistent pinned TF/provider binaries and restores scratch
links after boot. New native executions use native_safe.py: preserve the real
HOME, remove ambient AWS/TF settings and use explicit empty AWS config/credentials.
Only pinned offline fmt/init-backend-false/validate or verified cfn-lint; no AWS
plan/apply/deployment, application execution, model weights or student inference.

Private Kaggle v7 has 232 published IDs: 144 ready code rows, 62 blocked and 26
inspections. All 3,190 sealed files and 2,526 CSV paths were verified after actual
download. The 32 pilot IDs remain outside that primary index until final review.
The controller owns credentials, publication and download verification; do not
fabricate those statuses or copy credentials to the VM.

The full dataset target remains 1,000 accepted records, 50 audited independent
groups and eight architecture categories. Current fully accepted and audited
independent counts are zero, no split is frozen and no model has been selected.
Finish reviewed data/grouped freeze before equal-weight requirement-to-code,
requirement-to-blueprint and GOLD-blueprint-to-code comparison plus the ACTUAL-
predicted-blueprint diagnostic. No gold fallback, no test-based prompt tuning;
open-base selection precedes Kaggle LoRA training on train only. Save committed
source/bundle and hash-bound artifacts/progress before the 90-minute cap.
