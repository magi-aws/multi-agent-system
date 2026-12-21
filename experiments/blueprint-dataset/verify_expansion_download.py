"""Compare a real Kaggle download with all sealed bytes in its upload folder."""

import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verify(upload, download):
    manifest_bytes = (upload / "publication-manifest.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    if (download / "publication-manifest.json").read_bytes() != manifest_bytes:
        raise ValueError("Downloaded publication is not the expected version")
    if set(manifest["files"]) | {"publication-manifest.json", "dataset-metadata.json"} != {p.name for p in upload.iterdir()}:
        raise ValueError("Upload contains an unbound file")
    expected_download = {"publication-manifest.json"}
    sealed_files = 0
    for name, expected in manifest["files"].items():
        original = (upload / name).read_bytes()
        if sha(original) != expected:
            raise ValueError("Upload changed after sealing: " + name)
        if name.endswith(".zip"):
            folder = name[:-4]
            with ZipFile(upload / name) as archive:
                for entry in archive.namelist():
                    target = folder + "/" + entry
                    path = download / target
                    if path.is_symlink() or not path.resolve().is_relative_to(download.resolve()) or path.read_bytes() != archive.read(entry):
                        raise ValueError("Downloaded packet byte mismatch: " + target)
                    expected_download.add(target)
                    sealed_files += 1
        else:
            if (download / name).read_bytes() != original:
                raise ValueError("Downloaded top-level byte mismatch: " + name)
            expected_download.add(name)
    actual_download = {str(p.relative_to(download)) for p in download.rglob("*") if p.is_file()}
    if actual_download != expected_download:
        raise ValueError("Unexpected/missing downloaded file: " + str(sorted(actual_download ^ expected_download)[:5]))

    def rows(name):
        with (download / name).open(encoding="utf-8-sig") as handle:
            return list(csv.DictReader(handle))

    for name, count in manifest["top_csv_rows"].items():
        if len(rows(name)) != count:
            raise ValueError("Downloaded table count mismatch: " + name)
    index = rows("index.csv")
    expected_count = manifest["unique_candidates"]
    if expected_count not in (232, 264) or len(index) != expected_count or len({r["id"] for r in index}) != expected_count:
        raise ValueError("Combined index mismatch")
    inventory = manifest.get("index_inventory")
    if inventory:
        ids = json.dumps(sorted(r["id"] for r in index), ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
        if inventory["count"] != len(index) or inventory["ids_sha256"] != sha(ids):
            raise ValueError("Reviewed candidate ID inventory changed")
        if inventory["ready_code_targets"] != sum(bool(r["code"]) for r in index):
            raise ValueError("Reviewed code target count changed")
    sources = {r["source"]: r["disposition"] for r in rows("source-dispositions.csv")}
    paths_checked = 0
    for row in index:
        if row["accepted"] != "False" or row["training_ready"] != "False" or row["source_disposition"] != sources[row["source"]]:
            raise ValueError("Release status or descendant source hold mismatch")
        for field in ("input", "blueprint", "code", "plan", "review", "native", "catalog", "source_file", "rights"):
            if not row[field]:
                continue
            path = download / row[field]
            if not path.resolve().is_relative_to(download.resolve()) or not path.exists():
                raise ValueError("Unresolved downloaded index path: " + field + "=" + row[field])
            paths_checked += 1
        student = json.loads((download / row["input"]).read_bytes())
        blueprint = json.loads((download / row["blueprint"]).read_bytes())
        review = json.loads((download / row["review"]).read_bytes())
        if review["record_id"] != row["id"] or str(blueprint["ready"]) != row["ready"] or not student["conversation"]:
            raise ValueError("Downloaded case identity/readiness mismatch")
        if bool(row["code"]) != blueprint["ready"]:
            raise ValueError("Ready code target was lost")
    extra_path_tables = {
        "blueprint_summary.csv": ("blueprint",), "review-status.csv": ("review",),
        "source-rights.csv": ("rights",), "iacgen-coverage.csv": ("path",),
        "iacgen-parser-findings.csv": ("path",),
    }
    for name, fields in extra_path_tables.items():
        if not (download / name).exists():
            continue
        for row in rows(name):
            for field in fields:
                path = download / row[field]
                if not path.resolve().is_relative_to(download.resolve()) or not path.is_file():
                    raise ValueError("Unresolved downloaded table path: " + name + ":" + field)
                paths_checked += 1
    status = {task: dict(Counter(row[task] for row in index)) for task in
        ("requirements_to_blueprint", "requirements_to_code", "blueprint_to_code")}
    if inventory and status != inventory["task_statuses"]:
        raise ValueError("Reviewed task availability changed")
    return dict(status="PASS", unique_candidates=len(index), ready_code_targets=sum(bool(r["code"]) for r in index),
        sealed_files_compared=sealed_files, total_downloaded_files_compared=len(expected_download),
        csv_paths_checked=paths_checked, task_statuses=status,
        publication_manifest_sha256=sha(manifest_bytes), training_ready=False, formal_benchmark_allowed=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("upload", "download", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    result = verify(args.upload, args.download)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
