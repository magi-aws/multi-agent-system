"""Collect pinned AWS code seeds on Kaggle, keeping benchmark sources excluded."""

import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
from urllib.request import Request, urlopen

from blueprint_data import NATIVE_TYPES, code_fingerprint, digest, read_source

HF_REVISION = "dced854e79a6aadb89f12b3ba74b31720264ea40"
CFN_REVISION = "a0f43bc6d20813052892546f445037cf84c75b54"
EVAL_REVISION = "4a4e68a48d1d2bf3cb553a0afbcd173e1b519ff8"
MULTI_REVISION = "e3dd91b42c13f20a86fb23a2cf8a5d84126f6fc3"
LIMIT = 40_000_000


def fetch(url: str, limit=LIMIT) -> bytes:
    with urlopen(
        Request(url, headers={"User-Agent": "magi-blueprint-dataset/1.0"}), timeout=90
    ) as response:
        content = response.read(limit + 1)
    if len(content) > limit:
        raise ValueError("Source exceeds explicit download limit")
    return content


def write_json(path: Path, data) -> None:
    with path.open("x") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def benchmark_exclusions(output: Path) -> tuple[set, set]:
    fingerprints, cfn_names = set(), set()
    manifests = []
    sources = [
        (
            "iac-eval",
            f"https://huggingface.co/datasets/autoiac-project/iac-eval/resolve/{EVAL_REVISION}/data.csv",
        ),
        (
            "multi-iac-eval",
            f"https://huggingface.co/datasets/AmazonScience/Multi-IaC-Eval/resolve/{MULTI_REVISION}/test.csv",
        ),
    ]
    for name, url in sources:
        payload = fetch(url)
        rows = list(csv.DictReader(io.StringIO(payload.decode("utf-8-sig"))))
        parse_failures = 0
        for row in rows:
            if name == "iac-eval":
                programs = [(row.get("Reference output", ""), "terraform")]
            else:
                source_name = row.get("source", "").rsplit("_", 1)[0]
                if source_name.endswith((".yaml", ".yml", ".json")):
                    cfn_names.add(source_name)
                fmt = (
                    "cloudformation"
                    if row.get("type") == "cloudformation"
                    else "terraform"
                )
                programs = [
                    (row.get(column, ""), fmt) for column in ("initial", "expected")
                ]
            for code, fmt in programs:
                if not code.strip():
                    continue
                if code.startswith("```"):
                    code = "\n".join(code.splitlines()[1:-1])
                try:
                    fingerprints.add((fmt, code_fingerprint(code, fmt)))
                except Exception:  # noqa: BLE001 - count malformed external benchmark programs.
                    parse_failures += 1
        manifests.append(
            {
                "source": name,
                "url": url,
                "sha256": hashlib.sha256(payload).hexdigest(),
                "records": len(rows),
                "parse_failures": parse_failures,
            }
        )
    write_json(
        output / "benchmark-exclusions.json",
        {
            "datasets": manifests,
            "parsed_fingerprints": len(fingerprints),
            "cfn_source_names": sorted(cfn_names),
            "limitation": "Exact parsed code and filename exclusion only; not proof of semantic independence or pretraining decontamination. Benchmarks never become training seeds.",
        },
    )
    return fingerprints, cfn_names


def acceptable(code, fmt, exclusions):
    parsed = read_source(code, fmt)
    if not 1 <= len(parsed["resources"]) <= 4 or len(code) > 6500:
        raise ValueError("Seed outside pilot context/graph limits")
    if sum(len(row["properties"]) for row in parsed["resources"]) > 22:
        raise ValueError("Too many properties for first pilot")
    fingerprint = code_fingerprint(code, fmt)
    if (fmt, fingerprint) in exclusions:
        raise ValueError("Benchmark code collision")
    if any(
        marker in code
        for marker in ("-----BEGIN PRIVATE KEY", "-----BEGIN RSA PRIVATE KEY", "AKIA")
    ):
        raise ValueError("Potential embedded credentials")
    if fmt == "terraform" and any(
        token in code
        for token in (
            "for_each",
            "terraform_remote_state",
            "local.",
            "file(",
            "templatefile(",
        )
    ):
        raise ValueError(
            "External/dynamic context needs a project-aware collection pass"
        )
    if fmt == "cloudformation" and (
        "Transform" in parsed["parsed"]
        or "Conditions" in parsed["parsed"]
        or '"Fn::Transform"' in json.dumps(parsed["parsed"])
        or "Fn::Rain::" in code
        or any(token in code for token in ("CodeUri:", "TemplateURL:", "AWS::Include"))
    ):
        raise ValueError("Template needs unbundled transform/context")
    return parsed, fingerprint


def terraform_seeds(output, count, exclusions):
    url = f"https://huggingface.co/datasets/SASVAAI/terraform-multicloud/resolve/{HF_REVISION}/data/train.jsonl"
    selected, seen, reasons, bytes_read = [], set(), {}, 0
    shapes = {}
    request = Request(url, headers={"User-Agent": "magi-blueprint-dataset/1.0"})
    with urlopen(request, timeout=90) as response:
        for line_number, line in enumerate(response, 1):
            bytes_read += len(line)
            if bytes_read > LIMIT:
                break
            row = json.loads(line)
            if row.get("provider_family") != "aws" or row.get("license") not in {
                "MIT",
                "Apache-2.0",
            }:
                continue
            if row["repo"] in seen:
                continue
            if not set(row.get("resource_types", [])) <= set(NATIVE_TYPES):
                continue
            code = row["output"]
            try:
                parsed, fingerprint = acceptable(code, "terraform", exclusions)
            except Exception as error:  # noqa: BLE001 - quarantine an individual source parse failure.
                reasons[str(error).split(":")[0]] = (
                    reasons.get(str(error).split(":")[0], 0) + 1
                )
                continue
            shape = digest(
                sorted(
                    (resource["type"], sorted(resource["properties"]))
                    for resource in parsed["resources"]
                )
            )
            if shapes.get(shape, 0) >= 2:
                continue
            shapes[shape] = shapes.get(shape, 0) + 1
            seen.add(row["repo"])
            provenance = {
                "dataset": "SASVAAI/terraform-multicloud",
                "dataset_revision": HF_REVISION,
                "split": "train",
                "line_number": line_number,
                "repo": row["repo"],
                "file_path": row["file_path"],
                "declared_code_license": row["license"],
                "dataset_license": "CC-BY-4.0",
                "signature": row.get("signature"),
                "source_url": url,
                "source_row_sha256": hashlib.sha256(line).hexdigest(),
                "source_code_sha256": hashlib.sha256(code.encode()).hexdigest(),
                "upstream_commit": None,
                "license_verification": "dataset-declared; upstream grant/NOTICE must be retained before redistribution",
            }
            selected.append(
                {
                    "id": "tf-" + fingerprint[:16],
                    "source_format": "terraform",
                    "artifact_scope": "source_file_fragment",
                    "files": {"main.tf": code},
                    "source_request": {
                        "instruction": row["instruction"],
                        "input": row["input"],
                    },
                    "source_graph": {
                        key: value for key, value in parsed.items() if key != "parsed"
                    },
                    "provenance": provenance,
                    "family": "aws-graph:" + shape[:16],
                    "source_repository_group": row["repo"],
                    "fingerprint": fingerprint,
                    "checks": {
                        "parse": "PASS",
                        "terraform_validate": "NOT_RUN",
                        "deploy": "NOT_RUN",
                    },
                }
            )
            if len(selected) == count:
                break
    write_json(
        output / "terraform-collection.json",
        {
            "selected": len(selected),
            "requested": count,
            "streamed_bytes": bytes_read,
            "source_url": url,
            "rejection_reasons": reasons,
            "note": "Single-file fragments retained explicitly, never described as standalone deployable projects.",
        },
    )
    return selected


def cloudformation_seeds(output, count, exclusions, excluded_names):
    repo = "aws-cloudformation/aws-cloudformation-templates"
    tree_url = (
        f"https://api.github.com/repos/{repo}/git/trees/{CFN_REVISION}?recursive=1"
    )
    tree_payload = fetch(tree_url, 4_000_000)
    tree = json.loads(tree_payload)
    if tree.get("truncated"):
        raise ValueError("Incomplete source tree")
    paths = [
        row["path"]
        for row in tree["tree"]
        if row["type"] == "blob"
        and row["path"].endswith((".yaml", ".yml", ".json"))
        and not row["path"].startswith(".github/")
        and row.get("size", 0) <= 6500
    ]
    selected, reasons, seen, shapes = [], {}, set(), {}
    for path in sorted(paths):
        if Path(path).name in excluded_names:
            continue
        url = f"https://raw.githubusercontent.com/{repo}/{CFN_REVISION}/{path}"
        code = fetch(url, 20_000).decode()
        try:
            parsed, fingerprint = acceptable(code, "cloudformation", exclusions)
        except Exception as error:  # noqa: BLE001 - quarantine an individual source parse failure.
            reasons[str(error).split(":")[0]] = (
                reasons.get(str(error).split(":")[0], 0) + 1
            )
            continue
        if fingerprint in seen:
            continue
        shape = digest(
            sorted(
                (resource["type"], sorted(resource["properties"]))
                for resource in parsed["resources"]
            )
        )
        if shapes.get(shape, 0) >= 2:
            continue
        seen.add(fingerprint)
        shapes[shape] = shapes.get(shape, 0) + 1
        family = "aws-graph:" + shape[:16]
        selected.append(
            {
                "id": "cfn-" + fingerprint[:16],
                "source_format": "cloudformation",
                "artifact_scope": "template",
                "files": {Path(path).name: code},
                "source_request": None,
                "source_graph": {
                    key: value for key, value in parsed.items() if key != "parsed"
                },
                "provenance": {
                    "repo": repo,
                    "upstream_commit": CFN_REVISION,
                    "file_path": path,
                    "source_url": url,
                    "source_code_sha256": hashlib.sha256(code.encode()).hexdigest(),
                    "declared_code_license": "Apache-2.0",
                    "license_verification": "pinned repository grant",
                    "dataset_license": None,
                },
                "family": family,
                "source_repository_group": repo,
                "fingerprint": fingerprint,
                "checks": {"parse": "PASS", "cfn_lint": "NOT_RUN", "deploy": "NOT_RUN"},
            }
        )
        if len(selected) == count:
            break
    for name in ("LICENSE.txt", "NOTICE.txt"):
        url = f"https://raw.githubusercontent.com/{repo}/{CFN_REVISION}/{name}"
        (output / name).write_bytes(fetch(url, 100_000))
    write_json(
        output / "cloudformation-collection.json",
        {
            "selected": len(selected),
            "requested": count,
            "tree_url": tree_url,
            "tree_sha256": hashlib.sha256(tree_payload).hexdigest(),
            "candidate_files": len(paths),
            "rejection_reasons": reasons,
        },
    )
    return selected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--per-format", type=int, default=16)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    exclusions, names = benchmark_exclusions(args.output)
    seeds = terraform_seeds(args.output, args.per_format, exclusions)
    seeds += cloudformation_seeds(args.output, args.per_format, exclusions, names)
    with (args.output / "seeds.jsonl").open("x") as stream:
        for seed in seeds:
            stream.write(json.dumps(seed, ensure_ascii=False) + "\n")
    write_json(
        args.output / "collection-manifest.json",
        {
            "seeds": len(seeds),
            "per_format_requested": args.per_format,
            "source_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "seeds_sha256": hashlib.sha256(
                (args.output / "seeds.jsonl").read_bytes()
            ).hexdigest(),
            "formats": {
                fmt: sum(seed["source_format"] == fmt for seed in seeds)
                for fmt in ("terraform", "cloudformation")
            },
            "completion": "COLLECTED_CODE_SEEDS_NOT_TRAINING_LABELS",
        },
    )
    print(
        json.dumps(
            {
                "event": "code_seeds_collected",
                "count": len(seeds),
                "output": str(args.output),
            }
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
