"""Collect a pinned evaluation-only IaCGen snapshot; never execute upstream code."""

import argparse
import csv
from datetime import UTC, datetime
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import tarfile
from urllib.request import Request, urlopen

REVISION = "f2c609a104e4d2d81fd55c8a81d3510dfd5a65fb"
CSV_PATH = "Data/iac_with_difficulty_levels.csv"
CSV_SHA = "132b2d55021eb30c907b7c2edd2099a8557fca627b8c2f55c2a3916a6c286cea"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def git_blob(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


def safe_path(name):
    if not name or PurePosixPath(name).is_absolute() or any(p in ("", ".", "..") for p in name.split("/")) or "\\" in name:
        raise ValueError("Unexpected upstream path")
    return name


def write_exact(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.is_symlink() or path.read_bytes() != content:
            raise ValueError("Existing snapshot file differs: " + str(path))
    else:
        path.write_bytes(content)


def collect(root, app_reference):
    tree_bytes = (root / "upstream-tree.json").read_bytes()
    tree = json.loads(tree_bytes)
    if tree.get("truncated"):
        raise ValueError("Truncated Git tree cannot establish coverage")
    files = {entry["path"]: entry for entry in tree["tree"] if entry["type"] == "blob"}
    wanted = {name: entry for name, entry in files.items() if name.startswith("Data/") or name in {"README.md", "LICENSE", "NOTICE"}}
    if any(entry["mode"] not in {"100644", "100755"} for entry in wanted.values()):
        raise ValueError("Expected regular upstream files")
    url = f"https://codeload.github.com/Tianyi2/IaCGen/tar.gz/{REVISION}"
    cache = root / "upstream-snapshot.tar.gz"
    if cache.exists():
        archive_bytes = cache.read_bytes()
    else:
        with urlopen(Request(url, headers={"User-Agent": "MAGI-evaluation-snapshot/1"}), timeout=60) as response:
            archive_bytes = response.read(5_000_001)
        write_exact(cache, archive_bytes)
    if len(archive_bytes) > 5_000_000:
        raise ValueError("Unexpected snapshot size")
    data, prefix = {}, "IaCGen-" + REVISION + "/"
    with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:gz") as archive:
        for member in archive:
            if member.isdir() and member.name == prefix.rstrip("/"):
                continue
            if not member.name.startswith(prefix):
                raise ValueError("Unexpected archive prefix")
            name = member.name[len(prefix):]
            if member.isdir():
                continue
            safe_path(name)
            if name not in wanted:
                continue
            entry = wanted[name]
            if not member.isfile() or member.size != entry["size"] or name in data:
                raise ValueError("Archive inventory mismatch")
            content = archive.extractfile(member).read()
            if git_blob(content) != entry["sha"]:
                raise ValueError("Git blob mismatch: " + name)
            data[name] = content
    if set(data) != set(wanted) or sha(data[CSV_PATH]) != CSV_SHA:
        raise ValueError("Snapshot incomplete or CSV differs")
    rows = list(csv.DictReader(io.StringIO(data[CSV_PATH].decode("utf-8-sig"))))
    app = json.loads(app_reference.read_bytes())
    if app["revision"] != REVISION or app["source_sha256"] != CSV_SHA:
        raise ValueError("Unexpected prior evaluation snapshot")
    if len(rows) != 153 or len(app["cases"]) != 153 or len({r["row_number"] for r in rows}) != 153:
        raise ValueError("Unexpected case count")
    records, prior_trimmed = [], 0
    for row, case in zip(rows, app["cases"], strict=True):
        path = safe_path(row["ground_truth_path"].replace("\\", "/"))
        if not path.startswith("Data/groud_truth/template/"):
            raise ValueError("Unexpected reference location")
        content = data[path]
        # The existing app importer explicitly trims outer whitespace. Retain
        # the untouched CSV prompt here and only use that rule for comparison.
        if case["reference"]["path"] != path or case["reference"]["sha256"] != sha(content) or case["steps"][0]["message"] != row["prompt"].strip():
            raise ValueError("Prior evaluation request/reference differs")
        prior_trimmed += case["steps"][0]["message"] != row["prompt"]
        records.append(dict(id="iacgen:" + row["row_number"], row_number=int(row["row_number"]),
            prompt=row["prompt"], path=path, sha256=sha(content), git_blob=wanted[path]["sha"],
            difficulty=int(row["difficulty_level"]), format="cloudformation", role="evaluation_exclusion_only"))
    for name, content in data.items():
        write_exact(root / "source" / name, content)
    manifest = {"source/" + name: sha(content) for name, content in sorted(data.items())}
    write_exact(root / "benchmark-records.jsonl", b"".join((json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n").encode() for r in records))
    manifest["benchmark-records.jsonl"] = sha((root / "benchmark-records.jsonl").read_bytes())
    manifest["upstream-tree.json"] = sha(tree_bytes)
    write_exact(root / "snapshot-manifest.json", (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode())
    result = dict(revision=REVISION, repository="https://github.com/Tianyi2/IaCGen", collected_at=datetime.now(UTC).isoformat(),
        archive_url=url, archive_sha256=sha(archive_bytes), file_count=len(data), rows=153,
        unique_reference_paths=len({r["path"] for r in records}), csv_sha256=CSV_SHA,
        app_reference_sha256=sha(app_reference.read_bytes()), source_manifest_sha256=sha((root / "snapshot-manifest.json").read_bytes()),
        prior_template_hashes_match=153, prior_prompts_match_after_documented_outer_trim=True,
        prior_outer_trimmed_prompt_rows=prior_trimmed, raw_prompts_preserved=True, upstream_code_executed=False,
        role="evaluation_exclusion_only", training_ready=False)
    (root / "snapshot-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--app-reference", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(collect(args.output, args.app_reference)))


if __name__ == "__main__":
    main()
