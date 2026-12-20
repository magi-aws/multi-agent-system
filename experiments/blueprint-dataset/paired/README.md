# Agent A paired VM pilot v1

Run from this folder with Python assertions enabled. The profile pins this VM's bank, job directory and approved Linux amd64 executables. Use an isolated /tmp/av with ../requirements-native.txt, Terraform 1.17.2 in its bin and the unpacked HashiCorp AWS provider 6.36.0 in /tmp/mirror/registry.terraform.io/hashicorp/aws/6.36.0/linux_amd64. Verify official release checksums before installation.

1. Run /tmp/av/bin/python projects.py once for the offline static proofs. Use workspace approval for local plugin sockets if required. Never plan or apply. Checkpoints are exclusive. For a subsequent job select a fresh artifact directory and retain previous proofs separately.
2. Run /tmp/av/bin/python export.py dataset on the committed checkout. The VM job includes task.md. Source positions refer only to the hash-pinned bank. labels.py contains the agent-authored mapping and dialogue templates. Only manually selected single-resource cases are supported. Do not extend to other seeds by graph matching alone.
3. Run /tmp/av/bin/python verify.py to check serialized records, task availability, file hashes and ZIP round trip, then seal pending handoff files. Record hashes exclude the line terminator. No reviewer verdicts are created.

Inputs use turn and file IDs. Native identifiers are implementation bindings. The source graph is used only after author inspection, with explicit external context added for provider region, lookup, defaults, backend and IAM template context. No format translation or general equivalence checker is claimed. Provisional grouping conservatively combines related projects by resource type. Coverage is intentionally narrow and output-name variants share templates.
