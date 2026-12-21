# S01 — complete pinned Terraform source census

CPU collection/audit on VM or Kaggle, no model/API/GPU call. Keep source changes
in Git and raw/artifacts outside Git. Do not modify the running G04 worktree.

The old collector stopped after selecting 64 Terraform seeds, at 1,701,027
streamed bytes. That is a selection cap, not exhaustion of the upstream source.
The pinned upstream train object is 241,099,954 bytes, SHA-256
`229db17145be4d90bac2f10dd947d8e6e26cef15695e5aac008466f62a9161da`, at
`SASVAAI/terraform-multicloud` revision
`dced854e79a6aadb89f12b3ba74b31720264ea40`. Only this **train** file is used;
the upstream validation file does not become more MAGI training material.

Run `terraform_source_expansion.py snapshot` into a new external directory.
Require complete size and checksum equality, retain upstream README and tree
metadata. A partial download must not become a complete source census.

Run `scan` against the complete snapshot, the original source-bank seeds
SHA-256 `b996673c7d8f9b162031c47eca2cfaf369850d6d5de64bbc7ae4aabf7d006a13`,
and its exclusion manifest SHA-256
`ae053aa07f85ff6b5235399eedaeb92ee7775ba40af6f84df0dc0292f3a38686`.
Retained IaC-Eval and Multi-IaC-Eval CSVs must match that manifest; download
from the pinned URLs only if no matching cache is available.

Read to EOF regardless of the 256 selected-source cap. Preserve original
instruction/input/code bytes, exact source row hash and line number. Apply
the old bounded fragment profile and registry, reject unrepresented module
graphs, exclude known IDs and exact benchmark parsed collisions. Record
malformed external programs as unresolved, never as a successful comparison.
Prioritize new repositories/types and select at most one fragment per repo.

Export `index.csv`, `input/<id>.json`, `code/<id>/main.tf`, original candidate
JSONL, full row audit and hash manifest. There are no blueprint labels yet.
No source snapshot, repo count, shape count, parser PASS or file count clears
semantic alignment, rights/NOTICE, complete project context, external semantic
overlap, internal grouping, native validity or train/benchmark acceptance.
Keep all new candidates outside the published reviewed primary index.

After CPU results exist, queue their verified path/hash and actual counts for
the next worker. G04 final review of the existing 32 cases remains first.
Workers should select genuinely new architectures, retain/verify upstream
grant evidence, resolve original requirement/code disagreements, and create
paired labels plus appropriate full targets using the existing checklist.
Fresh independent-context double-check is required before any new publication
as reviewed examples. Do not invent native or model/teacher provenance.
