"""Retrieve pinned upstream code/license evidence without executing source files.

A dataset-declared license stays a declaration. This audit reports whether the
original bytes occur at a pinned upstream revision and retains grant evidence;
it does not infer rights from a repository name or silently approve a mismatch.
"""

import argparse
import hashlib
import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen


def sha(data):
    return hashlib.sha256(data).hexdigest()


@lru_cache(maxsize=256)
def fetch(url, limit=1_000_000):
    with urlopen(
        Request(url, headers={"User-Agent": "MAGI-source-provenance-audit"}), timeout=35
    ) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Source exceeds byte limit")
    return data


def detected_license(data):
    text = data.decode("utf-8", errors="replace")
    if "Apache License" in text and "Version 2.0" in text:
        return "Apache-2.0"
    if (
        "Permission is hereby granted, free of charge" in text
        and "THE SOFTWARE IS PROVIDED" in text
    ):
        return "MIT-0" if "MIT No Attribution" in text else "MIT-family-grant"
    return "UNCLASSIFIED_GRANT"


def audit(seed, output):
    prov = seed["provenance"]
    repo, source_path = prov["repo"], prov["file_path"]
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise ValueError("Invalid repository identifier")
    if not re.fullmatch(r"[a-z0-9-]+", seed["id"]):
        raise ValueError("Invalid source ID")
    if (
        PurePosixPath(source_path).is_absolute()
        or ".." in PurePosixPath(source_path).parts
    ):
        raise ValueError("Invalid source path")
    root = output / seed["id"]
    root.mkdir()
    result = {
        "source": seed["id"],
        "repo": repo,
        "source_path": source_path,
        "dataset_provenance": prov,
        "training_clearance": "NOT_GRANTED_BY_THIS_AUDIT",
        "status": "PENDING",
        "files": {},
        "errors": [],
    }
    try:
        revision = prov.get("upstream_commit")
        if revision is None:
            command = [
                "git",
                "-c",
                "credential.helper=",
                "ls-remote",
                "https://github.com/" + repo + ".git",
                "HEAD",
            ]
            proc = subprocess.run(
                command, capture_output=True, text=True, timeout=45, check=False
            )
            if proc.returncode:
                raise ValueError(
                    "Public upstream HEAD resolution failed (exit "
                    + str(proc.returncode)
                    + ")"
                )
            match = re.fullmatch(r"([a-f0-9]{40})\s+HEAD\s*", proc.stdout)
            if not match:
                raise ValueError("Upstream HEAD response is not a single commit")
            revision = match[1]
        if not re.fullmatch(r"[a-f0-9]{40}", revision):
            raise ValueError("Invalid upstream revision")
        result["resolved_upstream_commit"] = revision

        def retrieve(path, destination):
            url = f"https://raw.githubusercontent.com/{repo}/{revision}/{quote(path)}"
            content = fetch(url)
            target = root / destination
            target.write_bytes(content)
            result["files"][destination] = {
                "url": url,
                "sha256": sha(content),
                "bytes": len(content),
            }
            return content

        original = next(iter(seed["files"].values())).encode()
        if len(seed["files"]) != 1:
            raise ValueError(
                "Evidence audit currently expects one original upstream source file"
            )
        result["original_source_sha256"] = sha(original)
        if result["original_source_sha256"] != prov["source_code_sha256"]:
            raise ValueError("Original code bytes differ from source provenance")
        try:
            code = retrieve(source_path, "upstream-source.txt")
            if original == code:
                result["code_match"] = "EXACT_BYTES"
            elif original.replace(b"\r\n", b"\n").rstrip(b"\n") == code.replace(
                b"\r\n", b"\n"
            ).rstrip(b"\n"):
                result["code_match"] = "LINE_ENDINGS_ONLY"
            elif original and original in code:
                result["code_match"] = "EXACT_LITERAL_EXCERPT"
                result["excerpt_offset"] = code.index(original)
            else:
                result["code_match"] = "MISMATCH_OR_HISTORICAL_VERSION_REQUIRED"
        except HTTPError as error:
            result["code_match"] = "UPSTREAM_FILE_UNAVAILABLE"
            result["errors"].append({"stage": "code", "http_status": error.code})
        for path in ("LICENSE", "LICENSE.txt", "LICENSE.md", "COPYING"):
            try:
                grant = retrieve(path, "upstream-license.txt")
                result["upstream_license_path"] = path
                result["detected_grant"] = detected_license(grant)
                break
            except HTTPError as error:
                if error.code != 404:
                    raise
        for path in ("NOTICE", "NOTICE.txt"):
            try:
                retrieve(path, "upstream-notice.txt")
                result["upstream_notice_path"] = path
                break
            except HTTPError as error:
                if error.code != 404:
                    raise
        if "upstream_license_path" in result and result["code_match"] in {
            "EXACT_BYTES",
            "LINE_ENDINGS_ONLY",
            "EXACT_LITERAL_EXCERPT",
        }:
            result["status"] = "MATCHED_CODE_AND_PINNED_GRANT_EVIDENCE"
        result["limitations"] = [
            "Grant classification is textual evidence, not an automatic legal or redistribution approval.",
            "File-specific exceptions, retained notices and dataset attribution require source-level review.",
            "A current upstream mismatch does not establish the historical dataset license or original commit.",
        ]
    except Exception as error:  # noqa: BLE001 - preserve each source's evidence and failure independently.
        result["errors"].append({"stage": "upstream", "error": str(error)[:500]})
    (root / "audit.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bank", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=4, choices=range(1, 5))
    args = parser.parse_args()
    bank = args.bank.resolve(strict=True)
    bank_manifest = json.loads((bank / "content-manifest.json").read_bytes())
    for name, expected in bank_manifest.get("files", bank_manifest).items():
        path = bank / name
        if (
            path.is_symlink()
            or not path.resolve().is_relative_to(bank)
            or sha(path.read_bytes()) != expected
        ):
            raise ValueError("Input source bank hash/path mismatch: " + name)
    seeds = [
        json.loads(s) for s in (args.bank / "seeds.jsonl").read_text().splitlines()
    ]
    if len({seed["id"] for seed in seeds}) != len(seeds):
        raise ValueError("Duplicate input source IDs")
    args.output.mkdir(parents=True, exist_ok=False)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        results = list(pool.map(lambda seed: audit(seed, args.output), seeds))
    report = {
        "sources": results,
        "source_count": len(results),
        "source_bank_manifest_sha256": sha(
            (args.bank / "content-manifest.json").read_bytes()
        ),
        "script_sha256": sha(Path(__file__).read_bytes()),
        "training_ready": False,
    }
    (args.output / "source-rights-audit.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    )
    manifest = {
        str(p.relative_to(args.output)): sha(p.read_bytes())
        for p in args.output.rglob("*")
        if p.is_file()
    }
    (args.output / "content-manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n"
    )
    print(
        json.dumps(
            {
                "sources": len(results),
                "matched_evidence": sum(
                    r["status"] == "MATCHED_CODE_AND_PINNED_GRANT_EVIDENCE"
                    for r in results
                ),
                "output": str(args.output),
            }
        )
    )


if __name__ == "__main__":
    main()
