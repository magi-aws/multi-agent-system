"""Search bounded public file history for code mismatches left by R01.

The original bank and R01 report remain immutable. A matching historical code
version is audited again for its own pinned license/NOTICE; no model is called,
no upstream code is executed, and no source is granted training clearance.
"""

import argparse
import copy
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlencode

from source_rights_audit import audit, fetch, sha


def code_matches(original, candidate):
    if original == candidate:
        return "EXACT_BYTES"
    if original.replace(b"\r\n", b"\n").rstrip(b"\n") == candidate.replace(
        b"\r\n", b"\n"
    ).rstrip(b"\n"):
        return "LINE_ENDINGS_ONLY"
    if original and original in candidate:
        return "EXACT_LITERAL_EXCERPT"
    return None


def recover(seed, prior, output, candidates):
    root = output / seed["id"]
    root.mkdir()
    original = next(iter(seed["files"].values())).encode()
    if len(seed["files"]) != 1 or sha(original) != seed["provenance"]["source_code_sha256"]:
        raise ValueError("Original source bytes do not match provenance")
    repo, source_path = prior["repo"], prior["source_path"]
    revision = prior.get("resolved_upstream_commit")
    if not revision or not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ValueError("A pinned public upstream revision is required")
    result = {
        "source": seed["id"], "status": "PENDING", "repo": repo,
        "source_path": source_path, "anchored_head_commit": revision,
        "original_source_sha256": sha(original), "attempts": [],
        "training_clearance": "NOT_GRANTED_BY_THIS_AUDIT", "errors": [],
    }
    query = urlencode({"path": source_path, "sha": revision, "per_page": candidates})
    history_url = "https://api.github.com/repos/" + repo + "/commits?" + query
    result["history_query_url"] = history_url
    try:
        raw = fetch(history_url, 3_000_000)
        (root / "public-file-history.json").write_bytes(raw)
        result["history_response_sha256"] = sha(raw)
        history = json.loads(raw)
        if not isinstance(history, list) or len(history) > candidates:
            raise ValueError("Unexpected public history response")
        result["history_candidates"] = len(history)
        for item in history:
            commit = item["sha"]
            if not re.fullmatch(r"[a-f0-9]{40}", commit):
                raise ValueError("Invalid historical commit")
            url = f"https://raw.githubusercontent.com/{repo}/{commit}/{quote(source_path)}"
            attempt = {"commit": commit, "source_url": url}
            result["attempts"].append(attempt)
            try:
                code = fetch(url)
            except HTTPError as error:
                attempt["http_status"] = error.code
                if error.code in {403, 429}:
                    break
                continue
            attempt["sha256"] = sha(code)
            attempt["code_match"] = code_matches(original, code)
            if not attempt["code_match"]:
                continue
            derived = copy.deepcopy(seed)
            derived["provenance"]["upstream_commit"] = commit
            pinned_root = root / "pinned-evidence"
            pinned_root.mkdir()
            pinned = audit(derived, pinned_root)
            # Identify the added pin as recovery evidence, never original data.
            result["original_dataset_provenance"] = seed["provenance"]
            result["pinned_commit_basis"] = "bounded_public_file_history_recovery"
            result["recovered_upstream_commit"] = commit
            result["code_match"] = attempt["code_match"]
            result["pinned_audit_path"] = str(Path("pinned-evidence") / seed["id"] / "audit.json")
            result["pinned_audit_status"] = pinned["status"]
            result["status"] = pinned["status"]
            break
        result["limitations"] = [
            "Search is limited to this path, the anchored default-branch history and the candidate cap.",
            "No match does not establish absence from other paths, branches, renamed repositories or earlier history.",
            "Code and grant evidence do not automatically clear source-specific notices or dataset attribution.",
        ]
    except HTTPError as error:
        result["errors"].append({"stage": "public_history", "http_status": error.code})
    except (ValueError, KeyError, OSError) as error:
        result["errors"].append({"stage": "history", "kind": type(error).__name__})
    (root / "history-audit.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def verified_manifest(root, manifest_path):
    manifest = json.loads(manifest_path.read_bytes())
    for name, digest in manifest.get("files", manifest).items():
        path = root / name
        if path.is_symlink() or not path.resolve().is_relative_to(root) or sha(path.read_bytes()) != digest:
            raise ValueError("Manifest path/hash mismatch: " + name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bank", type=Path, required=True)
    parser.add_argument("--prior", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--candidates", type=int, default=30, choices=range(1, 51))
    args = parser.parse_args()
    bank, prior_root = args.bank.resolve(strict=True), args.prior.resolve(strict=True)
    verified_manifest(bank, bank / "content-manifest.json")
    verified_manifest(prior_root, prior_root / "content-manifest.json")
    seeds = {seed["id"]: seed for seed in [json.loads(line) for line in
        (bank / "seeds.jsonl").read_bytes().splitlines()]}
    prior = json.loads((prior_root / "source-rights-audit.json").read_bytes())
    selected = [row for row in prior["sources"] if
        row.get("code_match") == "MISMATCH_OR_HISTORICAL_VERSION_REQUIRED"]
    if len(selected) > 10:
        raise ValueError("This recovery batch is bounded to ten sources")
    args.output.mkdir(parents=True, exist_ok=False)
    results = [recover(seeds[row["source"]], row, args.output, args.candidates) for row in selected]
    report = {
        "finished": datetime.now(UTC).isoformat(), "sources_searched": len(results),
        "recovered_code_and_grant_evidence": sum(row["status"] ==
            "MATCHED_CODE_AND_PINNED_GRANT_EVIDENCE" for row in results),
        "sources": results, "original_r01_sha256": sha((prior_root / "source-rights-audit.json").read_bytes()),
        "original_bank_manifest_sha256": sha((bank / "content-manifest.json").read_bytes()),
        "script_sha256": sha(Path(__file__).read_bytes()), "model_calls": 0, "training_ready": False,
    }
    (args.output / "source-rights-history.json").write_text(json.dumps(report, indent=2) + "\n")
    manifest = {str(path.relative_to(args.output)): sha(path.read_bytes())
        for path in args.output.rglob("*") if path.is_file()}
    (args.output / "content-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps({key: report[key] for key in ["sources_searched",
        "recovered_code_and_grant_evidence", "model_calls", "training_ready"]}))


if __name__ == "__main__":
    main()
