"""Apply the B01 reviewers' concrete corrections; this grants no final approval."""

import argparse
import copy
from pathlib import Path

import jsonpatch
from review_run import digest, dump, jsonl, require, rows, sha
from revision import load_sealed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review-root", type=Path, required=True)
    parser.add_argument("--prior-manifest-sha256", required=True)
    args = parser.parse_args()
    root = args.review_root.resolve(strict=True)
    require(
        sha(root / "first-review/manifest.json") == args.prior_manifest_sha256,
        "pinned prior snapshot",
    )
    load_sealed(root / "first-review")
    prior = root / "first-review"
    recs, _ = rows(prior / "metadata/records.jsonl")
    align, _ = rows(prior / "metadata/source-alignment.jsonl")
    _reviews, _ = rows(prior / "metadata/case-review.jsonl", "record_id")
    diffs, _ = rows(prior / "metadata/proposed-lineage-diffs.jsonl")
    patches = []
    for k, r in recs.items():
        source = r["source"]
        before = {
            "gold": r["gold"],
            "plan": r["implementation_plan"],
            "alignment": align[k],
        }
        after = copy.deepcopy(before)
        b, a, p = after["gold"], after["alignment"], after["plan"]
        why = []
        if k in diffs:
            a["diff"] = diffs[k]["proposed_diff"]
            why.append(
                "Replace corrupted hunk with a byte-replayed source diff including the missing terminal newline marker."
            )
        if source == "tf-9d39d6421cd4b32b" and r["scenario"] != "edit":
            ref = b["resources"][0]["properties"]["tags"]["ExportToS3"]
            ref["type"] = "boolean"
            path = "/resources/0/properties/tags/ExportToS3/type"
            quote = (
                "a tag `ExportToS3` set to a boolean value"
                if r["language"] == "en"
                else "thẻ ExportToS3 nhận giá trị logic"
            )
            b["evidence"].append({"path": path, "source": "turn:0", "quote": quote})
            a["bindings"]["input_types"] = {ref["parameter"]: "bool"}
            if p:
                assert (
                    'variable "cloudwatch_logs_export" { type = bool }'
                    in r["reference_code"]["main.tf"]
                )
                p["bindings"] = a["bindings"]
            why.append(
                "Require a boolean tag input before AWS string coercion. The existing Terraform variable already has type bool."
            )
        if k == "tf-3b1eb0710b810b6c-edit":
            lookup = p["bindings"]["ami_lookup"][0]["aws_ami"]["ubuntu"]
            b["constraints"]["image_lookup"] = {
                "owners": lookup["owners"],
                "most_recent": lookup["most_recent"],
                "filters": lookup["filter"],
            }
            for path, quote in [
                ("owners", 'owners = ["099720109477"]'),
                ("most_recent", "most_recent = true"),
                (
                    "filters",
                    'filter {\n    name   = "name"\n    values = ["ubuntu/images/hvm-ssd/ubuntu-focal-20.04-amd64-server-*"]\n  }',
                ),
            ]:
                b["evidence"].append(
                    {
                        "path": "/constraints/image_lookup/" + path,
                        "quote": quote,
                        "source": "file:main.tf",
                    }
                )
            a["analysis"] = p["decisions"][0] = (
                "Preserve the attached owner ID, filter, most_recent selection and existing provider pin unchanged. Image availability is untested."
            )
            why.append(
                "Retain only literal attached AMI lookup fields. Remove unsupported owner and release attribution and stale migration step."
            )
        if source == "tf-c6804d25c8a5b73c":
            a["bindings"].update(inputs=["env"], optional_defaults={"env": "dev"})
            if p:
                p["bindings"] = a["bindings"]
            if r["scenario"] == "edit":
                a["analysis"] = p["decisions"][0] = (
                    "Preserve the inline CIDR, env default, provider region and S3 backend. Do not create a bucket."
                )
            why.append(
                "Include the optional environment input and default in implementation bindings. Do not change the network or state backend."
            )
        if source == "cfn-02e5a37c95d2456a":
            a["bindings"].update(
                inputs=["AdministrationAccountId"],
                input_types={"AdministrationAccountId": "String"},
                policy="Preserve the template parameter name, logical ID and trust references exactly.",
            )
            if p:
                p["bindings"] = a["bindings"]
            why.append(
                "Bind the required account parameter already present in the attachment. Keep the trust policy unchanged."
            )
        if r["scenario"] == "edit":
            a["target_context"] = (
                "Target diff uses the visible attachment as baseline. Original source context is separate."
            )
            a["source_to_attachment_notes"] = a["extra_in_reference"]
            a["extra_in_reference"] = []
            a["original_fragment_gaps"] = [
                x for x in a["unmet_in_reference"] if x != "requested addition absent"
            ]
            a["unmet_in_reference"] = ["requested addition absent"]
            why.append(
                "Separate original fragment gaps from attached baseline and scoped edit."
            )
        if source == "tf-e35432ea355fcc7e":
            assert b["questions"][0]["path"] == "/constraints/identical_tags"
            b["questions"][0]["path"] = "/resources/0/properties/tags"
            a["agent_audit"]["question_target"] = b["questions"][0]["path"]
            why.append(
                "Point the blocking question at the missing tag map. The equality constraint still propagates the response to the subnet."
            )
        if why:
            ops = jsonpatch.make_patch(before, after).patch
            assert ops and jsonpatch.apply_patch(before, ops) == after
            patches.append(
                {
                    "id": k,
                    "reason": why,
                    "before_sha256": digest(dump(before)),
                    "patch": ops,
                }
            )
    jsonl(root / "repair-instructions.jsonl", patches)


if __name__ == "__main__":
    main()
