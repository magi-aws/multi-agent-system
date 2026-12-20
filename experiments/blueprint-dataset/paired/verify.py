"""Creator-side structural checks, not an independent semantic verdict."""

import csv, json, zipfile
from export import (
    job,
    sha,
    dump,
    tree,
    filehash,
    save,
    checklist,
    tasks,
    pending,
    bp,
    seeds,
)


def read(p):
    return json.loads(p.read_text())


def rows(p):
    return [json.loads(line) for line in p.read_text().splitlines()]


def verify(root):
    meta = root / "metadata"
    manifest = tree(root)
    manifest.pop("metadata/content-manifest.json")
    assert manifest == read(meta / "content-manifest.json")
    index = list(csv.DictReader(open(root / "index.csv", encoding="utf-8-sig")))
    records = rows(meta / "records.jsonl")
    ids = [x["id"] for x in records]
    assert len(ids) == len(set(ids)) and ids == [x["id"] for x in index]
    assert ids == [
        x["id"]
        for x in csv.DictReader(
            open(root / "blueprint_summary.csv", encoding="utf-8-sig")
        )
    ]
    views = {}
    for t in tasks:
        data = rows(root / f"views/pending/{t}.jsonl")
        views[t] = {x["id"]: x for x in data}
        assert len(views[t]) == len(data)
        assert set(views[t]) == {x["id"] for x in records if t in x["task_view_hashes"]}
        for split in ["train", "validation", "test"]:
            assert not rows(root / f"views/{split}/{t}.jsonl")
    for r, a, review in zip(
        records,
        rows(meta / "source-alignment.jsonl"),
        rows(meta / "case-review.jsonl"),
        strict=True,
    ):
        key = r["id"]
        b = r["gold"]
        student = r["student"]
        files = r["reference_code"]
        assert a["id"] == key == review["record_id"]
        assert sha(dump(a)) == r["alignment_sha256"]
        assert sha(dump(review)) == r["review_sha256"]
        assert set(checklist["required_per_record_review_fields"]) <= review.keys()
        assert len(review["checks"]) == 40
        assert (
            review == read(root / r["review"])
            and review["verdict"] == pending
            and not r["training_ready"]
        )
        assert student == read(root / r["input"]) and b == read(root / r["blueprint"])
        bp.validate_blueprint(b, student["conversation"], student["files"])
        if r["origin"] == "original_pair":
            req = seeds[r["source"]]["source_request"]
            assert (
                student["conversation"][0]["content"]
                == req["instruction"] + "\n\n" + req["input"]
            )
        assert bool(student["files"]) == (r["scenario"] in ["edit", "inspect"])
        for folder, mapping in [("input", student["files"]), ("code", files)]:
            d = root / folder / key
            assert d.exists() == bool(mapping)
            assert {p.name: p.read_text() for p in d.glob("*")} == mapping
        assert bool(files) == b["ready"]
        if files:
            plan = read(root / r["plan"])
            path, kind = plan["native"].split("#")
            proof = read(root / path)["proof"][kind]
            assert proof["sha256"] == sha(files[proof["file"]])
            assert all(x["exit"] == 0 for x in proof["commands"])
        if b["intent"] == "inspect":
            assert not b["questions"] and list(r["task_view_hashes"]) == tasks[:1]
        else:
            assert len(r["task_view_hashes"]) == 3
        for task, h in r["task_view_hashes"].items():
            view = views[task][key]
            assert sha(dump(view)) == h
            assert view["input"] == (
                student
                if task != tasks[2]
                else dict(blueprint=b, files=student["files"])
            )
            if task == tasks[0]:
                assert view["target"] == b
            elif files:
                assert view["target"] == dict(status="ready", files=files)
            else:
                assert (
                    view["target"]
                    == dict(
                        status="needs_clarification", files={}, questions=b["questions"]
                    )
                    and b["questions"]
                )
    return {r["id"]: sha(dump(r)) for r in records}


def package():
    root = job / "dataset"
    hashes = verify(root)
    meta = root / "metadata"
    report = read(meta / "dataset-audit.json")
    run = read(meta / "construction-recheck-manifest.json")
    archive = job / "pilot-20261220-a01.zip"
    content = tree(root)
    with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED) as z:
        for path in content:
            z.write(root / path, "dataset/" + path)
    with zipfile.ZipFile(archive) as z:
        assert len(z.namelist()) == len(content)
        for path, h in content.items():
            assert sha(z.read("dataset/" + path)) == h
    save(
        job / (archive.name + ".sha256"),
        filehash(archive) + "  " + archive.name + "\n",
        True,
    )
    result = dict(
        report,
        source_commit=run["source_commit"],
        teacher=run,
        artifact_root=str(job),
        artifacts={
            str(p.relative_to(job)): filehash(p)
            for p in [
                archive,
                meta / "content-manifest.json",
                meta / "records.jsonl",
                root / "index.csv",
                *sorted((job / "native").glob("*.json")),
            ]
        },
        initial_attempt="Sandbox TF provider handshakes failed. See native/. Approved reruns under native-v2 are packaged.",
        completed=[
            "bank hash verification",
            "candidate generation",
            "schema and visible evidence",
            "static validation",
            "serialized view and ZIP hash checks",
        ],
        record_hash_algorithm="SHA256 of UTF-8 records.jsonl line excluding LF",
        record_hashes=hashes,
    )
    save(job / "ready-for-review.json", result, True)
    save(job / "result.json", result, True)
    save(
        job / "progress.json",
        dict(
            phase=pending,
            records=len(hashes),
            manifest=filehash(job / "ready-for-review.json"),
        ),
    )
    print(filehash(archive), len(hashes), len(content))


if __name__ == "__main__":
    package()
