"""Collect pinned, unlabelled CloudFormation sources from distinct AWS sample projects.

This inventory keeps whole templates, including unsupported resource types. It
does not create student requests, approved labels, runnable projects, or splits.
"""

import argparse
import hashlib
import json
import re
from pathlib import Path, PurePosixPath
from urllib.parse import quote
from urllib.request import Request, urlopen

import yaml
from blueprint_data import NATIVE_TYPES, CfnLoader

REPOS = (
    "aws-samples/ecs-refarch-cloudformation",
    "aws-samples/aws-codebuild-samples",
    "aws-samples/amazon-cloudfront-secure-static-site",
    "aws-samples/private-application-with-custom-domain-name",
    "aws-samples/aws-blog-grpc-kinesis",
    "aws-samples/aws-cdk-project-template-for-devops",
)


def fetch(url, limit):
    request = Request(url, headers={"User-Agent": "MAGI-IaC-source-inventory"})
    with urlopen(request, timeout=45) as response:
        payload = response.read(limit + 1)
    if len(payload) > limit:
        raise ValueError("Source exceeds byte limit")
    return payload


def sha(payload):
    return hashlib.sha256(payload).hexdigest()


def save(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as handle:
        handle.write(payload)
    return {"path": str(path), "sha256": sha(payload), "bytes": len(payload)}


def collect(repo, output, maximum):
    root = output / repo.replace("/", "__")
    commit_payload = fetch(
        f"https://api.github.com/repos/{repo}/commits/HEAD", 1_000_000
    )
    commit = json.loads(commit_payload)["sha"]
    tree_payload = fetch(
        f"https://api.github.com/repos/{repo}/git/trees/{commit}?recursive=1", 4_000_000
    )
    tree = json.loads(tree_payload)
    if tree.get("truncated"):
        raise ValueError("Incomplete source tree")
    save(root / "evidence/commit.json", commit_payload)
    save(root / "evidence/tree.json", tree_payload)
    blobs = [r for r in tree["tree"] if r["type"] == "blob"]
    notices = [
        r
        for r in blobs
        if "/" not in r["path"]
        and r["path"].lower().startswith(("license", "notice", "readme"))
    ]
    grants = []
    for row in notices:
        path = row["path"]
        payload = fetch(
            f"https://raw.githubusercontent.com/{repo}/{commit}/{quote(path)}", 300_000
        )
        info = save(root / "context" / path, payload)
        info["path"] = str(Path(info["path"]).relative_to(output))
        grants.append({**info, "source_path": path})
    has_license = any(r["source_path"].lower().startswith("license") for r in grants)
    candidates = [
        r
        for r in blobs
        if (
            r["path"].endswith((".yaml", ".yml", ".json", ".template"))
            or ("cloudformation/" in r["path"] and not PurePosixPath(r["path"]).suffix)
        )
        and not r["path"].startswith((".github/", "node_modules/"))
        and 50 < r.get("size", 0) <= 350_000
    ]
    candidates.sort(
        key=lambda r: (
            not any(
                x in r["path"].lower() for x in ("template", "cloudformation", "vpc")
            ),
            r.get("size", 0),
            r["path"],
        )
    )
    selected, errors = [], []
    for row in candidates[: max(12, maximum * 4)]:
        if len(selected) >= maximum:
            break
        path = row["path"]
        parts = PurePosixPath(path).parts
        if PurePosixPath(path).is_absolute() or ".." in parts:
            raise ValueError("Unsafe repository path")
        url = f"https://raw.githubusercontent.com/{repo}/{commit}/{quote(path)}"
        payload = fetch(url, 350_000)
        text = payload.decode("utf-8")
        # AWSTemplateFormatVersion is optional; many official samples omit it.
        if not re.search(r'(?m)^\s*(?:Resources|"Resources")\s*:', text):
            continue
        info = save(root / "templates" / path, payload)
        info["path"] = str(Path(info["path"]).relative_to(output))
        record = {
            "id": "cfn-project-"
            + sha((repo + "@" + commit + ":" + path).encode())[:16],
            "repo": repo,
            "upstream_commit": commit,
            "source_path": path,
            "source_url": url,
            "source_request": None,
            "origin": "code_only",
            "review_status": "UNLABELLED",
            "training_ready": False,
            "artifact_scope": "whole_template_not_verified_project",
            "license_evidence_present": has_license,
            "license_eligibility": "PENDING_MANUAL_GRANT_REVIEW",
            "native_check": "NOT_RUN",
            "deploy": "NOT_RUN",
            **info,
        }
        try:
            parsed = yaml.load(text, Loader=CfnLoader)
            resources = parsed.get("Resources", {})
            if not isinstance(resources, dict):
                raise TypeError("Resources is not a mapping")
            types = sorted({r.get("Type", "<missing>") for r in resources.values()})
            record.update(
                {
                    "parse": "PASS",
                    "resource_count": len(resources),
                    "resource_types": types,
                    "unsupported_types": [t for t in types if t not in NATIVE_TYPES],
                    "parameters": sorted(parsed.get("Parameters", {})),
                    "transform": parsed.get("Transform"),
                    "context_review": "PENDING: nested stacks, assets, imports and all behaviours",
                }
            )
        except Exception as error:  # noqa: BLE001 - preserve each unsupported template in inventory.
            record.update({"parse": "FAIL", "parse_error": str(error)[:500]})
        selected.append(record)
    return {
        "repo": repo,
        "commit": commit,
        "grant_files": grants,
        "candidate_paths": len(candidates),
        "templates": selected,
        "errors": errors,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--maximum-per-project", type=int, default=4, choices=range(1, 7)
    )
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    inventory = {
        "status": "UNLABELLED_SOURCE_INVENTORY",
        "training_ready": False,
        "source_repositories": [],
        "failures": [],
    }
    for repo in REPOS:
        try:
            result = collect(repo, args.output, args.maximum_per_project)
            inventory["source_repositories"].append(result)
            print(
                json.dumps({"repo": repo, "templates": len(result["templates"])}),
                flush=True,
            )
        except Exception as error:  # noqa: BLE001 - checkpoint project failures without losing earlier sources.
            inventory["failures"].append({"repo": repo, "error": str(error)[:500]})
            print(json.dumps(inventory["failures"][-1]), flush=True)
        (args.output / "inventory.json").write_text(
            json.dumps(inventory, indent=2) + "\n"
        )
    files = {
        str(p.relative_to(args.output)): sha(p.read_bytes())
        for p in args.output.rglob("*")
        if p.is_file()
    }
    (args.output / "content-manifest.json").write_text(
        json.dumps({"files": files}, indent=2) + "\n"
    )


if __name__ == "__main__":
    main()
