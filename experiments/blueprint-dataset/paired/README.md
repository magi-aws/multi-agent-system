# Agent A paired VM pilot v1

Run from this folder with Python assertions enabled. The profile pins this VM's bank, job directory and approved Linux amd64 executables. Use an isolated /tmp/av with ../requirements-native.txt, Terraform 1.17.2 in its bin and the unpacked HashiCorp AWS provider 6.36.0 in /tmp/mirror/registry.terraform.io/hashicorp/aws/6.36.0/linux_amd64. Verify official release checksums before installation.

1. Run /tmp/av/bin/python projects.py once for the offline static proofs. Use workspace approval for local plugin sockets if required. Never plan or apply. Checkpoints are exclusive. For a subsequent job select a fresh artifact directory and retain previous proofs separately.
2. Run /tmp/av/bin/python export.py dataset on the committed checkout. The VM job includes task.md. Source positions refer only to the hash-pinned bank. labels.py contains the agent-authored mapping and dialogue templates. Only manually selected single-resource cases are supported. Do not extend to other seeds by graph matching alone.
3. Run /tmp/av/bin/python verify.py to check serialized records, task availability, file hashes and ZIP round trip, then seal pending handoff files. Record hashes exclude the line terminator. No reviewer verdicts are created.

Inputs use turn and file IDs. Native identifiers are implementation bindings. The source graph is used only after author inspection, with explicit external context added for provider region, lookup, defaults, backend and IAM template context. No format translation or general equivalence checker is claimed. Provisional grouping conservatively combines related projects by resource type. Coverage is intentionally narrow and output-name variants share templates.

## Reviewing a sealed pilot

The legacy creator commands above require an explicitly named, fresh
`MAGI_CREATOR_RUN=creator-<batch>` under the VM artifact directory. They
refuse the historical pilot name. Use `review_run.py` for review. It imports
the contract and pinned native hash helper only, never the creator pipeline.

Run with the pinned Python environment, assertions enabled and bytecode
writes disabled. Supply `--profile /absolute/path/to/profile.json` and an
action. Keep the profile, worker scripts, data and artifacts outside Git.
The profile has absolute paths `bank`, `pilot`, `output`, hashes `bank_pin`
for content-manifest.json and `pilot_pin` for ready-for-review.json, plus
an `assignments` object. Use a fresh review-prefixed sibling directory of
the pilot. List sorted halves of the pilot IDs under `review_a` and
`review_b`. List nonoverlapping bank source IDs under `annotate_a` and
`annotate_b`. The review profile covers the 68-row pilot, three pending
task views and at least 12 distinct additional bank families per author.

1. Run `audit` to validate immutable inputs, teacher Git blobs, native
   profiles, per-project proof logs, views and assignments. It runs no IaC.
2. Reviewers deliver checklist-based JSONL under review-shards. Annotators
   deliver records.jsonl, alignment.jsonl and context.jsonl under their
   own candidate-shards subdirectories. Use source and language to form
   candidate IDs. Preserve the supplied instruction and request separated
   by two newlines. Review and annotate in separate agent contexts.
3. Run the `annotate_a` and `annotate_b` actions once each to materialize
   the corresponding immutable review snapshots. Optional preliminary
   review files are review-shards/check_a.jsonl and check_b.jsonl.
4. Commit source changes before `package`. Packaging regenerates and
   compares both snapshots, checks hashes and external references,
   replays proposed lineage patches in temporary directories, checks
   the exported CSV, files, views and ZIP, and writes result.json. It
   refuses existing outputs. All releases remain gated. Retain progress
   and the per-worker private traces alongside the exported dataset.

The verifier covers structural consistency and the single-file static
profile. It depends on per-case agent review for semantic decisions,
including translation quality, provider behavior and scope. There is
no automatic approval of source rights, semantic equivalence or splits.

## B01 repairs after the VM checkpoint

`revision.py --profile <revision-profile.json> integrate` seals the merged first
review. `repair_b01.py --review-root <review directory>
--prior-manifest-sha256 <manifest hash>` creates the case-specific JSON patches
from that snapshot. Then `revision.py --profile <revision-profile.json> revise`
applies them into a new, sealed `revised-payload`; `verify` checks its bindings.
Run these commands on the VM with the existing pinned environment and
`jsonpatch==1.33`. Existing inputs and sealed outputs are never replaced.

The revised payload is input for fresh reviewers. Its `training_ready` and
`benchmark_allowed` flags remain false. It has no accepted records, assigned
splits, final approval, or claim that a repaired row passed a second review.
Every retained final row and applicable task view still needs a fresh semantic
review tied to the final hashes.

## B01 independent final review

`final_review.py` is specific to the two pinned B01 manifests. Run from this
directory with the existing B01 interpreter and its installed dependencies.
The inputs outside Git include the original bank, pilot, both snapshots and
`final-review-f01/` with progress, review-context.json and three fresh
reviewer JSONL files. The coordinator records the completed shard hashes in
review-context.json. A decision binds to raw JSONL bytes excluding the LF.
Check, export once from a clean source commit, then verify the folder and ZIP.

```bash
/tmp/b01/bin/python -B -m unittest test_final_review test_revision test_review_run
/tmp/b01/bin/python -B final_review.py check --review-root "$REVIEW_ROOT"
/tmp/b01/bin/python -B final_review.py export --review-root "$REVIEW_ROOT"
/tmp/b01/bin/python -B final_review.py verify --review-root "$REVIEW_ROOT"
```

The review root contains `first-review/` and `revised-payload/`. The packet
preserves the sealed record and view lines and files, archiving the former
pending decision and both snapshot manifests under `metadata/history/`.
Current semantic outcomes are in the packet index and final review files.
A scope PASS permits private inspection only. Ready intake without a project
has withheld writers. Rights, benchmark exclusions, independent grouping,
splits, freeze and publication have separate gates. Changed data requires
new pins and fresh reviews. The exporter refuses unresolved content and
existing destinations. It does not run native tools or publish data.
