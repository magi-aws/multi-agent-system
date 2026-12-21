# Dataset checkpoint — 2026-12-21, G04 / S01

## Published and verified

Private [Kaggle paired review dataset, version 8](https://www.kaggle.com/datasets/phanmnhtn/magi-aws-blueprint-paired-review-20261220)
contains **264 candidate IDs**: 160 ready code targets, 78 blocked dialogues,
26 inspections. All 740 applicable task views PASS; 52 inspection writer views
are N/A. This is still **zero fully accepted records**, zero audited independent
groups, no frozen split, no formal model selection, and no LoRA training.

The added 32 pilot records have initial review followed by final review in two
fresh controller contexts, `/root/pilot_final_dialog` and
`/root/pilot_final_positive`. All 96 views and 368 applicable semantic checks
PASS; 48 code checks are N/A for blocked cases. No payload changed. Exact model
build/reasoning settings were unreported; these are machine reviews, not human
gold. Eight existing static CFN proofs were reused only after full-context hash
verification. No new native executions were claimed.

Controller final artifacts on VM:
`/home/ubuntu/magi-dataset-artifacts/controller-final-pilot-20261221-g04/`.
The live worker's stages/decisions were unchanged during that isolated handoff.
Result SHA-256:
`49e2af469daa555fa3c8553b95b4ebe42faf7ac830fb4313ab237f913ac25cbc`.

Actual Kaggle download was compared with all 3,504 sealed files and all 3,527
downloaded files; 2,830 CSV paths resolved. Corrupted pilot code was rejected
in local preflight. Publication manifest SHA-256:
`adb8da21d1131ca142a0922c25b11a5629b9d29c582a2babedbe6fc0e5bca4d6`.
Controller evidence is under the local `.iac-agent/blueprint-20261220/` prefix:
`paired-review-publication-check-v8.json`, `paired-review-release-v8.json`,
`paired-review-publish-v8/` and `paired-review-roundtrip-v8/`.

## New source inventory, not new labels

S01 completed a full EOF census of the pinned 241,099,954-byte upstream **train**
file: 74,909 rows; 5,063 parse-screened new fragments from 3,258 repositories.
Selected 256 fragments from 256 repositories absent from the original bank,
covering all 16 current canonical resource types. This selection favors new
types and is not class-balanced (135 SQS and 13 EFS resource occurrences).
Repo/shape counts are not audited independent groups. No new blueprint labels,
native validity, semantic alignment, rights approval or split clearance follows.

VM source artifacts:
`/home/ubuntu/magi-dataset-artifacts/terraform-source-expansion-20261221-s01/`.
Full raw source stays on VM. `source-discovery-s01.zip` (526 files) SHA-256:
`acdf060973d0549f853161f4b904191f2d69071bc67ad069236abbdc948d0d8e`.
Local readable CSV/input/code and verified transfer are in
`.iac-agent/blueprint-20261220/source-expansion-s01/`.

Separate CPU grant-evidence collection finished for 32 diverse selected sources:
13 exact upstream file matches, 31 retained root LICENSE candidates. These are
evidence counts, not matched-grant or training approvals. Remaining mismatches,
actual terms and ancestor/subdirectory conditions still need assessment.
VM path: `/home/ubuntu/magi-dataset-artifacts/source-rights-20261221-s01/`.
The 69-file `source-rights-s01.zip` SHA-256 is
`d65d3c3fe8754bb304b8d85aea0e19ca42358c59a4ac52cde6658c7d0c77f29a`.
These sources are outside the published 264 paired candidates.

## Worker status and next checkpoint

G04's explicit backend check allowed ordinary usage at 11:11:53 UTC, and its
one permitted resume started at 11:11:55 UTC, PID 4782. At 11:16 UTC it remained
WORKER_RUNNING and had actually spawned three worker contexts. Its reported
tasks were two further pilot reviews and an IaCGen semantic-lead review.

G04 subsequently exited at 11:27:53 UTC with exit 1 and a workspace-credit
error. Recovery verified 130 files and source commit
`955cbad6ed79ab685b531eb715fc698ec699a60f`. It added 16 ready TF and 16 blocked
CFN first-stage records (96 views), with eight static TF proofs. Neither new
shard had submitted initial decisions at recovery; these 32 are outside v8.
Its further I01 triage and internal family observations also remain partial,
without global clearance. The source is merged into the controller branch.

Additional controller updates were stored using `codex queue`. Live consumption
by the running `codex exec` was **not confirmed**; do not report queue success
as acknowledgement. Do not use `queue --resume` to create another model run
while G04 is active. Supply this checkpoint directly in the next resume task.

Next work: collect actual G04 outputs without duplicating existing IDs; reconcile
any further review findings; add CFN blocked dialogues and TF ready positives;
assess S01 source evidence and meaningful new architectures; resolve external
semantic leads, internal groups, source rights and split coverage. Preserve the
five CFN exclusions, two TF quarantines and seven unresolved original grants.
Freeze only after applicable gates pass, then benchmark all three required
directions. The existing VPC/S3 preview harness needs broader scoring before a
formal comparison. Select the base model before any Kaggle LoRA run.
