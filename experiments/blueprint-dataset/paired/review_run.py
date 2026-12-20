"""Read a sealed pilot and separate worker shards. No creator entry point imports."""

import argparse
import csv
import hashlib
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
REPO = BASE.parents[1]
sys.path.insert(0, str(BASE))
import blueprint_data as bp
from native import tools

CHECKLIST = json.loads((BASE / "dataset-quality-checklist-v1.json").read_bytes())
TASKS = CHECKLIST["primary_task_views"]
PENDING = "PENDING_REVIEW"


def require(ok, where):
    if not ok:
        raise ValueError(f"Integrity or policy mismatch at {where}")


def digest(data):
    return hashlib.sha256(
        data if isinstance(data, bytes) else data.encode()
    ).hexdigest()


def sha(path):
    return digest(path.read_bytes())


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False)


def read(path):
    return json.loads(path.read_bytes())


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not isinstance(value, bytes):
        if not isinstance(value, str):
            value = (
                json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
            )
        value = value.encode()
    with path.open("xb") as stream:
        stream.write(value)


def jsonl(path, rows):
    write(path, "".join(dump(x) + "\n" for x in rows))


def keyed(items, key="id"):
    out = {}
    for row in items:
        require(row[key] not in out, row[key])
        out[row[key]] = row
    return out


def rows(path, key="id"):
    lines = path.read_bytes().splitlines()
    data = keyed(map(json.loads, lines), key)
    return data, dict(zip(data, map(digest, lines), strict=True))


def tree(folder):
    return {
        p.relative_to(folder).as_posix(): sha(p)
        for p in sorted(folder.rglob("*"))
        if p.is_file()
    }


def table(path, data):
    with path.open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(data[0]))
        writer.writeheader()
        writer.writerows(data)
    with path.open(encoding="utf-8-sig", newline="") as f:
        require(
            list(csv.DictReader(f))
            == [{k: str(v) for k, v in row.items()} for row in data],
            path,
        )


def fileset(root, name, pin):
    path = root / name
    require(sha(path) == pin, path)
    manifest = read(path)
    for key, h in manifest.items():
        f = root / key
        require(f.resolve().is_relative_to(root) and sha(f) == h, f)
    return manifest


def output_root(config):
    bank, pilot, out = (
        Path(config[k]).resolve(strict=True) for k in ["bank", "pilot", "output"]
    )
    require(
        out.parent == pilot.parent
        and out != pilot
        and not out.is_relative_to(bank)
        and not bank.is_relative_to(out)
        and not out.is_relative_to(REPO)
        and re.fullmatch(r"review-[\w-]+", out.name),
        out,
    )
    return bank, pilot, out


def request(seed):
    req = seed["source_request"]
    return req["instruction"] + "\n\n" + req["input"]


def audit_proof(profile, pilot, record, bindings):
    """Only bind an isolated single-file project to its own exact command log."""
    ref = record["implementation_plan"]["native"]
    filename, kind = ref.split("#")
    require(re.fullmatch(r"metadata/native/\d+.json", filename), ref)
    log = pilot / "dataset" / filename
    require(log.read_bytes() == (pilot / "native-v2" / log.name).read_bytes(), ref)
    result = read(log)
    require(result["profile"] == profile, ref)
    proof = result["proof"][kind]
    names = tree(pilot / "dataset/code" / record["id"])
    require(
        names == {proof["file"]: proof["sha256"]} and proof["status"] == "PASS", ref
    )
    cmds = proof["commands"]
    tf = record["format"] == "terraform"
    expected = (
        [
            ["terraform", "fmt", "-check"],
            [
                "terraform",
                "init",
                "-input=false",
                "-backend=false",
                "-plugin-dir=/tmp/mirror",
            ],
            ["terraform", "validate", "-json"],
        ]
        if tf
        else [["cfn-lint", proof["file"]]]
    )
    require([c["command"] for c in cmds] == expected, ref)
    for c in cmds:
        require(
            c["exit"] == 0
            and c["stdout_sha256"] == digest(c["output"])
            and c["stderr_sha256"] == digest(""),
            ref,
        )
    if tf:
        val = json.loads(cmds[-1]["output"])
        require(
            val["valid"]
            and val["error_count"] == 0
            and "Installed hashicorp/aws v6.36.0" in cmds[1]["output"],
            ref,
        )
    previous = read(pilot / "native" / log.name)["proof"][kind]
    require(previous["sha256"] == proof["sha256"], ref)
    context = dict(
        project=names, commands=expected, runner=sha(HERE / "native.py"), tools=profile
    )
    key = digest(dump(context))
    item = bindings.setdefault(
        key,
        dict(
            proof=ref,
            proof_sha256=sha(log),
            project=names,
            commands=expected,
            initial=previous["status"],
            initial_log_sha256=sha(pilot / "native" / log.name),
            status="PASS",
            records=[],
        ),
    )
    require(item["proof"] == ref, ref)
    item["records"].append(record["id"])


def validate_view(record, task, view):
    student, bp_target, code = (
        record["student"],
        record["gold"],
        record["reference_code"],
    )
    expected_input = (
        dict(blueprint=bp_target, files=student["files"])
        if task == TASKS[2]
        else student
    )
    if task == TASKS[0]:
        expected_target = bp_target
    elif code:
        expected_target = dict(status="ready", files=code)
    else:
        require(bp_target["questions"] and not bp_target["ready"], record["id"])
        expected_target = dict(
            status="needs_clarification", files={}, questions=bp_target["questions"]
        )
    require(
        view == dict(id=record["id"], input=expected_input, target=expected_target),
        (task, record["id"]),
    )


def inspect_pilot(cfg):
    bank, pilot, out = output_root(cfg)
    root = pilot / "dataset"
    meta = root / "metadata"
    fileset(bank, "content-manifest.json", cfg["bank_pin"])
    handoff = pilot / "ready-for-review.json"
    require(sha(handoff) == cfg["pilot_pin"], handoff)
    info = read(handoff)
    require(
        info["training_ready"] is False
        and info["status"] == PENDING
        and info["teacher"]["bank_manifest"] == cfg["bank_pin"],
        handoff,
    )
    for k, v in info["artifacts"].items():
        require(sha(pilot / k) == v, k)
    content = fileset(
        root,
        "metadata/content-manifest.json",
        info["artifacts"]["dataset/metadata/content-manifest.json"],
    )
    require(
        tree(root)
        == dict(
            content,
            **{"metadata/content-manifest.json": sha(meta / "content-manifest.json")},
        ),
        root,
    )
    for filename, h in info["teacher"]["scripts"].items():
        script = (HERE / filename) if (HERE / filename).exists() else BASE / filename
        original = subprocess.check_output(
            [
                "git",
                "show",
                info["source_commit"] + ":" + str(script.relative_to(REPO)),
            ],
            cwd=REPO,
        )
        require(digest(original) == h, filename)
        if filename in [
            "native.py",
            "blueprint_data.py",
            "dataset-quality-checklist-v1.json",
        ]:
            require(sha(script) == h, script)
    # After a reboot the validation binaries may no longer be installed.
    # Only accept a previously pinned audit if *all* reconstructed bindings
    # match, including commands, runner, tool profile and every file hash.
    cached = None
    if cfg.get("native_audit_sha256"):
        path = out / "proof-audit.json"
        require(sha(path) == cfg["native_audit_sha256"], path)
        cached = read(path)
    profile = cached["profile"] if cached else tools()
    require(
        profile == info["teacher"]["tools"]
        and {"cfn-lint==1.64.0", "PyYAML==6.0.4"} <= set(profile["packages"]),
        "toolchain",
    )
    seeds, _ = rows(bank / "seeds.jsonl")
    for sid, s in seeds.items():
        for name, text in s["files"].items():
            require(
                sha(bank / "code" / sid / name)
                == digest(text)
                == s["provenance"]["source_code_sha256"],
                sid,
            )
        if s.get("source_request"):
            require(
                (bank / "input" / f"{sid}.txt").read_bytes()
                in [request(s).encode(), (request(s) + "\n").encode()],
                sid,
            )
    records, hashes = rows(meta / "records.jsonl")
    require(hashes == info["record_hashes"] and len(hashes) == 68, "records")
    a = cfg["assignments"]
    require(
        a["review_a"] == sorted(records)[:34] and a["review_b"] == sorted(records)[34:],
        "halves",
    )
    new = a["annotate_a"] + a["annotate_b"]
    old = {r["source"] for r in records.values()}
    require(
        min(len(a["annotate_a"]), len(a["annotate_b"])) >= 12
        and len(new) == len(set(new))
        and not old.intersection(new),
        "assignments",
    )
    require(
        all(
            seeds[s]["source_format"] == "terraform" and seeds[s]["source_request"]
            for s in new
        ),
        "paired sources",
    )
    require(
        len({seeds[s]["family"] for s in new}) == len(new)
        and not {seeds[s]["family"] for s in old} & {seeds[s]["family"] for s in new},
        "family overlap",
    )
    with (root / "index.csv").open(encoding="utf-8-sig", newline="") as f:
        idx = keyed(csv.DictReader(f))
    require(set(idx) == set(records), "index")
    viewdata = {t: rows(root / f"views/pending/{t}.jsonl") for t in TASKS}
    for t, (data, _) in viewdata.items():
        require(
            set(data) == {k for k, r in records.items() if t in r["task_view_hashes"]},
            t,
        )
    bindings = {}
    for k, r in records.items():
        s = seeds[r["source"]]
        inp, b, code = r["student"], r["gold"], r["reference_code"]
        require(
            read(root / r["input"]) == inp
            and read(root / r["blueprint"]) == b
            and not r["training_ready"],
            k,
        )
        require(read(root / "provenance" / s["id"] / "seed.json") == s, k)
        require(
            all(
                idx[k][field] == str(r[field])
                for field in [
                    "input",
                    "blueprint",
                    "source",
                    "language",
                    "ready",
                    "origin",
                    "scenario",
                ]
            ),
            k,
        )
        if r["origin"] == "original_pair":
            require(inp["conversation"][0]["content"] == request(s), k)
        bp.validate_blueprint(b, inp["conversation"], inp["files"])
        for folder, files in [("input", inp["files"]), ("code", code)]:
            require(
                tree(root / folder / k)
                == {name: digest(text) for name, text in files.items()},
                k,
            )
        require(bool(code) == b["ready"] == r["ready"], k)
        if code:
            require(read(root / r["plan"]) == r["implementation_plan"], k)
            audit_proof(profile, pilot, r, bindings)
        require(
            set(r["task_view_hashes"])
            == set(TASKS[:1] if b["intent"] == "inspect" else TASKS),
            k,
        )
        for t, h in r["task_view_hashes"].items():
            data, task_hashes = viewdata[t]
            require(task_hashes[k] == h, k)
            validate_view(r, t, data[k])
    require(
        len(bindings)
        == sum(len(read(f)["proof"]) for f in (meta / "native").glob("*.json")),
        "unused proof",
    )
    audit = dict(
            pilot_commit=info["source_commit"],
            profile=profile,
            profile_sha256=digest(dump(profile)),
            runner_sha256=sha(HERE / "native.py"),
            scope="Single file in clean temporary directory per pinned native.py. Binding key hashes project map, runner, commands and tool profile. No deployment or semantic inference.",
            initial=Counter(x["initial"] for x in bindings.values()),
            distinct=len(bindings),
            rows=sum(len(x["records"]) for x in bindings.values()),
            bindings=bindings,
        )
    require(cached is None or cached == audit, "native binding drift")
    return seeds, records, audit


def new_records(out, worker, seeds, assigned):
    folder = out / "candidate-shards" / worker
    manifest = read(folder / "manifest.json")
    for name in ["records.jsonl", "alignment.jsonl", "context.jsonl"]:
        require(sha(folder / name) == manifest["files"][name], name)
    data, record_hash = rows(folder / "records.jsonl")
    alignment, ah = rows(folder / "alignment.jsonl", "source")
    context, ch = rows(folder / "context.jsonl", "source")
    require(set(assigned) == set(alignment) == set(context), worker)
    require(
        set(data) == {s + "-" + lang for s in assigned for lang in ("en", "vi")}, worker
    )
    for sid, audit in alignment.items():
        seed = seeds[sid]
        text = request(seed)
        raw = seed["files"]["main.tf"]
        require(
            audit["source_request"] == seed["source_request"]
            and audit["original_request_sha256"] == digest(text)
            and audit["source_code_sha256"] == digest(raw)
            and audit["provenance"] == seed["provenance"]
            and context[sid]["native_validate"] == "NOT_RUN"
            and audit["record_ids"] == [sid + "-en", sid + "-vi"],
            sid,
        )
        for category in ("matched", "unmet_requirements", "extra_behavior", "implementation_choices", "unverified"):
            for note in audit[category]:
                bp.pointer_get(data[sid + "-en"]["gold"], note["path"])
                require(all(q and q in text for q in note["request_quotes"]), sid)
                for item in note["code_evidence"]:
                    match = re.fullmatch(r"main\.tf#L([1-9][0-9]*)", item["path"])
                    require(match and raw.splitlines()[int(match[1]) - 1] == item["quote"], sid)
    for k, x in data.items():
        sid, lang = x["source"], x["language"]
        seed = seeds[sid]
        require(
            k == sid + "-" + lang
            and x["origin"] == ("translation" if lang == "vi" else "original_pair"),
            k,
        )
        b, student = x["gold"], x["student_input"]
        [turn] = student["conversation"]
        text = turn["content"]
        require(
            student
            == dict(
                conversation=[dict(content=text, role="user", source_id="turn:0")],
                files={},
                file_sources=[],
            ),
            k,
        )
        require((text == request(seed)) == (lang == "en") and text.strip(), k)
        require(
            x["review_status"] == PENDING
            and x["training_ready"] is False
            and not x.get("reference_code"),
            k,
        )
        bp.validate_blueprint(b, student["conversation"], {})
        require(
            b["output_format"] == "terraform"
            and b["intent"] == "create"
            and not b["observed_resources"],
            k,
        )
        other = data[sid + ("-vi" if lang == "en" else "-en")]["gold"]
        require(
            all(
                b[f] == other[f] for f in ["intent", "ready", "region", "output_format", "resources", "constraints"]
            ),
            k,
        )
        catalog = {
            field: b[field]
            for field in (
                "intent",
                "region",
                "resources",
                "constraints",
                "output_format",
                "ready",
            )
        }
        record = dict(
            id=k,
            source=sid,
            repository=seed["provenance"]["repo"],
            family=seed["family"],
            format="terraform",
            origin=x["origin"],
            language=lang,
            entry_point="conversation",
            scenario="translation" if lang == "vi" else "original_request",
            teacher="agent_authored",
            worker=worker,
            run=out.name,
            template=None,
            revision=1,
            split="pending",
            training_ready=False,
            split_group="provisional:" + seed["family"],
            review_status=PENDING,
            student=student,
            gold=b,
            catalog=catalog,
            input=f"input/{k}.json",
            blueprint=f"blueprint/{k}.json",
            review=f"review/{k}.json",
            code="",
            plan="",
            reference_code={},
            implementation_plan=None,
            ready=b["ready"],
            resource=",".join(sorted({r["type"] for r in b["resources"]})),
            shard_record_sha256=record_hash[k],
            alignment_source_sha256=ah[sid],
            context_source_sha256=ch[sid],
            translation_of=sid + "-en" if lang == "vi" else None,
            writer_policy=(
                "WITHHELD: unapproved source fragment"
                if b["ready"]
                else "clarification only"
            ),
            native="NOT_RUN" if b["ready"] else "NOT_APPLICABLE",
        )
        yield record, dict(
            id=k,
            source=sid,
            origin=x["origin"],
            agent_audit=alignment[sid],
            reference={n: digest(t) for n, t in seed["files"].items()},
            target={},
            review=PENDING,
        ), context[sid]


def materialize_new(cfg, worker, folder):
    bank, _, out = output_root(cfg)
    fileset(bank, "content-manifest.json", cfg["bank_pin"])
    seeds, _ = rows(bank / "seeds.jsonl")
    records = []
    views = {t: [] for t in TASKS}
    for r, _, _ in new_records(out, worker, seeds, cfg["assignments"][worker]):
        key = r["id"]
        write(folder / r["input"], dump(r["student"]) + "\n")
        write(folder / r["blueprint"], dump(r["gold"]) + "\n")
        r["task_view_hashes"] = {}
        for task in TASKS[:1] if r["ready"] else TASKS:
            view = dict(
                id=key,
                input=(
                    r["student"]
                    if task != TASKS[2]
                    else dict(blueprint=r["gold"], files={})
                ),
                target=(
                    r["gold"]
                    if task == TASKS[0]
                    else dict(
                        status="needs_clarification",
                        files={},
                        questions=r["gold"]["questions"],
                    )
                ),
            )
            validate_view(r, task, view)
            views[task].append(view)
            r["task_view_hashes"][task] = digest(dump(view))
        records.append(r)
    for task in TASKS:
        jsonl(folder / f"views/pending/{task}.jsonl", views[task])
    jsonl(folder / "metadata/records.jsonl", records)
    write(folder / "manifest.json", tree(folder))
    return records


def verified_reviews(folder, worker, expected, records, root):
    f = folder / (worker + ".jsonl")
    verdicts, _ = rows(f, "record_id")
    require(set(verdicts) == set(expected), worker)
    for k, v in verdicts.items():
        r = records[k]
        require(
            set(CHECKLIST["required_per_record_review_fields"]) <= v.keys()
            and v["human_review"] is False,
            k,
        )
        require(
            v["record_revision"] == r["revision"]
            and v["reviewer"]
            and v["review_context"]
            and v["reviewed_at"],
            k,
        )
        require(
            v["input_sha256"] == sha(root / r["input"])
            and v["blueprint_sha256"] == sha(root / r["blueprint"]),
            k,
        )
        require(v["reference_code_hashes"] == tree(root / "code" / k), k)
        require(
            {t: h for t, h in v["task_view_hashes"].items() if h is not None}
            == r["task_view_hashes"],
            k,
        )
        require(
            v["verdict"] in ["PASS", "PENDING", "FAIL"]
            and (v["verdict"] != "FAIL" or v["issues"]),
            k,
        )
        require(set(v["task_verdicts"]) == set(TASKS), k)
        for task, decision in v["task_verdicts"].items():
            require(
                decision["reason"] and decision["status"] in CHECKLIST["status_values"],
                k,
            )
            if task in r["task_view_hashes"]:
                require(decision["status"] != "NOT_APPLICABLE", k)
            elif r["scenario"] == "inspect":
                require(decision["status"] == "NOT_APPLICABLE", k)
            else:
                require(decision["status"] == "PENDING", k)
        for issue in v["issues"]:
            require(issue["path"] and issue["reason"] and issue["quote"], k)
        checks = keyed(v["checks"], "check_id")
        require(checks and set(checks) <= {t["id"] for t in CHECKLIST["checks"]}, k)
        for check in checks.values():
            require(
                set(CHECKLIST["check_result_fields"]) <= check.keys()
                and check["reason"]
                and check["status"] in CHECKLIST["status_values"],
                k,
            )
    return verdicts


def stage(cfg, worker):
    out = output_root(cfg)[2]
    with TemporaryDirectory(dir=out) as tmp:
        folder = Path(tmp)
        records = materialize_new(cfg, worker, folder)
        dest = out / ("snapshot-" + worker)
        require(not dest.exists(), dest)
        folder.rename(dest)
        print(dest, len(records), sha(dest / "manifest.json"))


def followup_reviews(out, worker, records, folder):
    # Preliminary semantic notes never promote a new candidate to accepted.
    name = worker.replace("annotate", "check")
    f = out / "review-shards" / (name + ".jsonl")
    if f.exists():
        return verified_reviews(f.parent, name, records, records, folder)
    return {}


def source_similarity(seeds):
    from itertools import combinations

    def tokens(s):
        return set(re.findall(r"[a-z0-9_]+", s.lower()))

    def jaccard(a, b):
        return round(len(a & b) / max(len(a | b), 1), 4)

    pairs = []
    for left, right in combinations(sorted(seeds), 2):
        a, b = seeds[left], seeds[right]
        code = jaccard(*(tokens("\n".join(x["files"].values())) for x in [a, b]))
        req = (
            jaccard(*(tokens(x["source_request"]["input"]) for x in [a, b]))
            if a["source_request"] and b["source_request"]
            else None
        )
        pairs.append(
            dict(
                left=left,
                right=right,
                code_similarity=code,
                request_similarity=req,
                same_repo=a["provenance"]["repo"] == b["provenance"]["repo"],
                same_family=a["family"] == b["family"],
                same_fingerprint=a["fingerprint"] == b["fingerprint"],
            )
        )
    return sorted(pairs, key=lambda p: -p["code_similarity"])


def case_status(r, root):
    return dict(
        record_id=r["id"],
        record_revision=r["revision"],
        reviewer=None,
        human_review=False,
        review_context=None,
        review_run=None,
        reviewed_at=None,
        checks=[],
        issues=[],
        verdict=PENDING,
        input_sha256=sha(root / r["input"]),
        blueprint_sha256=sha(root / r["blueprint"]),
        reference_code_hashes={},
        task_view_hashes=r["task_view_hashes"],
        task_availability={
            t: "AVAILABLE" if t in r["task_view_hashes"] else "WITHHELD" for t in TASKS
        },
    )


def assemble(cfg, dest, commit):
    bank, pilot, out = output_root(cfg)
    src = pilot / "dataset"
    seeds, records, proof = inspect_pilot(cfg)
    pilot_ids = set(records)
    meta = dest / "metadata"
    assignments = cfg["assignments"]
    reviews = {}
    shards = {}
    alignments, _ = rows(src / "metadata/source-alignment.jsonl")
    contexts = keyed(read(bank / "source-audit.json"))
    worker_context = {}
    for worker in ["review_a", "review_b"]:
        reviews.update(
            verified_reviews(
                out / "review-shards", worker, assignments[worker], records, src
            )
        )
    require(set(reviews) == pilot_ids, "pilot review coverage")
    authors = [
        {dump(reviews[k]["reviewer"]) for k in assignments[w]}
        for w in ["review_a", "review_b"]
    ]
    require(
        all(len(a) == 1 for a in authors) and authors[0].isdisjoint(authors[1]),
        "reviewer separation",
    )
    pilot_hash = read(pilot / "ready-for-review.json")["record_hashes"]
    for k, v in reviews.items():
        r = records[k]
        require(
            v["record_line_sha256"] == pilot_hash[k]
            and v["alignment_line_sha256"] == r["alignment_sha256"],
            k,
        )
        require(
            v["record_revision"] == r["revision"]
            and v["plan_sha256"] == (sha(src / r["plan"]) if r["plan"] else None),
            k,
        )
        require(v["attachment_sha256"] == tree(src / "input" / k), k)
        require(v["semantic_verdict"] in ["PASS", "FAIL", "PENDING"], k)
    for key, h in proof["bindings"].items():
        for k in h["records"]:
            reviews[k]["coordinator_native_binding"] = key
            reviews[k]["coordinator_native_status"] = "PASS"
    view_roots = [src]
    for k in pilot_ids:
        reviews[k]["reviewed_record_sha256"] = pilot_hash[k]
    for worker in ["annotate_a", "annotate_b"]:
        snap = out / ("snapshot-" + worker)
        manifest = read(snap / "manifest.json")
        require(tree(snap) == {**manifest, "manifest.json":sha(snap/"manifest.json")}, snap)
        new, _ = rows(snap / "metadata/records.jsonl")
        require(set(new)=={s+'-'+lang for s in assignments[worker] for lang in ('en','vi')}, worker)
        notes = followup_reviews(out, worker, new, snap)
        for r, alignment, context in new_records(
            out, worker, seeds, assignments[worker]
        ):
            k = r["id"]
            require(k not in records, k)
            require(new[k] == dict(r,task_view_hashes=new[k]["task_view_hashes"]), k)
            records[k] = new[k]
            alignments[k] = alignment
            worker_context[r["source"]] = context
            reviews[k] = case_status(new[k], snap)
            if k in notes:
                reviews[k]["preliminary_review"] = notes[k]
        view_roots.append(snap)
        write(meta / "shards" / worker / "snapshot-manifest.json", (snap / "manifest.json").read_bytes())
        write(meta / "shards" / worker / "manifest.json", (out / "candidate-shards" / worker / "manifest.json").read_bytes())
        for name in ["records", "alignment", "context"]:
            f = out / "candidate-shards" / worker / (name + ".jsonl")
            shards[str(f.relative_to(out))] = sha(f)
            write(meta / "shards" / worker / f.name, f.read_bytes())
    for name in ("review_a", "review_b", "check_a", "check_b"):
        f = out / "review-shards" / (name + ".jsonl")
        if f.is_file():
            shards[str(f.relative_to(out))] = sha(f)
            write(meta / "shards" / f.name, f.read_bytes())
    for f in [
        "LICENSE.txt",
        "NOTICE.txt",
        "benchmark-exclusions.json",
        "collection-manifest.json",
        "terraform-collection.json",
        "cloudformation-collection.json",
    ]:
        write(
            dest / "provenance/collection-evidence" / f,
            (bank / "collection-evidence" / f).read_bytes(),
        )
    selected = {r["source"]: seeds[r["source"]] for r in records.values()}
    audit = []
    for sid, s in sorted(selected.items()):
        prov = dest / "provenance" / sid
        write(prov / "seed.json", s)
        if s.get("source_request"):
            write(prov / "request.txt", (bank / "input" / (sid + ".txt")).read_bytes())
        for n, raw in s["files"].items():
            require(Path(n).name == n and n.endswith((".tf", ".yaml", ".json")), n)
            write(prov / n, raw)
        audit.append(
            dict(
                source=sid,
                bank_audit=contexts[sid],
                worker_audit=worker_context.get(sid),
                alignment_ids=[r["id"] for r in records.values() if r["source"] == sid],
                provenance=tree(prov),
                rights=s["provenance"].get("license_verification"),
            )
        )
    write(meta / "source-context-audit.json", audit)
    write(meta / "native-audit.json", proof)
    for f in sorted((src / "metadata/native").glob("*.json")):
        write(meta / "native" / f.name, f.read_bytes())
        write(
            meta / "initial-native" / f.name, (pilot / "native" / f.name).read_bytes()
        )
    write(meta / "schema.json", bp.BLUEPRINT_SCHEMA)
    write(meta / "checklist.json", CHECKLIST)
    write(meta / "pilot-handoff.json", (pilot / "ready-for-review.json").read_bytes())
    write(meta / "pilot-records.jsonl", (src / "metadata/records.jsonl").read_bytes())
    write(
        meta / "pilot-creator-review.jsonl",
        (src / "metadata/case-review.jsonl").read_bytes(),
    )
    write(
        meta / "pilot-source-alignment.jsonl",
        (src / "metadata/source-alignment.jsonl").read_bytes(),
    )
    references = {}
    for a in alignments.values():
        if "agent_audit" in a:
            references[a["source"]] = a["agent_audit"]
    for sid, a in references.items():
        require(a["reference_status"] in ["QUARANTINED", "WITHHELD"], sid)
        if a["reference_status"] == "QUARANTINED":
            write(
                dest / "quarantine" / (sid + ".json"),
                dict(original="provenance/" + sid + "/main.tf", audit=a),
            )
    table(
        dest / "source-references.csv",
        [
            dict(
                source=sid,
                architecture=a["architecture"],
                status=a["reference_status"],
                repair=a["repair_required"],
                raw_reference="provenance/" + sid + "/main.tf",
            )
            for sid, a in sorted(references.items())
        ],
    )
    index = []
    summary = []
    repairs = []
    for k, r in records.items():
        origin = src if k in pilot_ids else out / ("snapshot-" + r["worker"])
        v = reviews[k]
        for field in ["input", "blueprint", "plan"]:
            if r[field]:
                write(dest / r[field], (origin / r[field]).read_bytes())
        for group, data in [
            ("input", r["student"]["files"]),
            ("code", r["reference_code"]),
        ]:
            for name, raw in data.items():
                write(dest / group / k / name, raw)
        text = "\n".join(
            " ".join(t[field] for field in ["source_id", "role", "content"])
            for t in r["student"]["conversation"]
        )
        write(
            dest / f"input/{k}.txt",
            text + "\n" + "\n".join(r["student"]["file_sources"]),
        )
        if k in pilot_ids:
            require(sha(dest / f"input/{k}.txt") == sha(src / f"input/{k}.txt"), k)
            r["review_status"] = v["verdict"]
            r["pilot_record_sha256"] = pilot_hash[k]
        write(dest / r["review"], dump(v) + "\n")
        r["review_sha256"] = digest(dump(v))
        r["alignment_sha256"] = digest(dump(alignments[k]))
        notes = v.get("preliminary_review", v)
        for issue in notes["issues"]:
            repairs.append(
                dict(
                    id=k,
                    review_stage="pilot" if k in pilot_ids else "preliminary",
                    revision=r["revision"],
                    review_sha256=r["review_sha256"],
                    issue=issue,
                    disposition="OPEN",
                )
            )
        row = {
            key: r[key]
            for key in [
                "id",
                "source",
                "repository",
                "family",
                "split_group",
                "split",
                "format",
                "language",
                "scenario",
                "origin",
                "resource",
                "entry_point",
                "ready",
                "review_status",
                "training_ready",
                "input",
                "blueprint",
                "plan",
                "code",
                "review",
            ]
        }
        row.update(
            input_text=text,
            preliminary_verdict=notes["verdict"] if k not in pilot_ids else "",
            issues=len(notes["issues"]),
            writer_policy=r.get(
                "writer_policy",
                "inspect only" if r["scenario"] == "inspect" else "pilot candidate",
            ),
        )
        index.append(row)
        b = r["gold"]
        summary.append(
            dict(
                id=k,
                intent=b["intent"],
                region=b["region"] or "",
                resources=len(b["resources"]),
                observed=len(b["observed_resources"]),
                types=r["resource"],
                constraints=", ".join(b["constraints"]),
                questions=len(b["questions"]),
                conflicts=len(b["conflicts"]),
                proposals=len(b["proposals"]),
                evidence=len(b["evidence"]),
                ready=b["ready"],
                blueprint=r["blueprint"],
            )
        )
    table(dest / "index.csv", index)
    table(dest / "blueprint_summary.csv", summary)
    jsonl(meta / "records.jsonl", records.values())
    jsonl(meta / "source-alignment.jsonl", alignments.values())
    jsonl(meta / "case-review.jsonl", reviews.values())
    jsonl(meta / "repair-list.jsonl", repairs)
    if repairs:
        table(
            dest / "repairs.csv",
            [
                dict(
                    id=x["id"],
                    stage=x["review_stage"],
                    path=x["issue"]["path"],
                    reason=x["issue"]["reason"],
                    quote=x["issue"]["quote"],
                    status=x["disposition"],
                )
                for x in repairs
            ],
        )
    for t in TASKS:
        fn = f"views/pending/{t}.jsonl"
        write(dest / fn, b"".join((folder / fn).read_bytes() for folder in view_roots))
        for split in ("train", "validation", "test"):
            write(dest / f"views/{split}/{t}.jsonl", "")
    write(meta / "source-similarity.json", source_similarity(selected))
    write(
        meta / "construction-recheck-manifest.json",
        dict(
            source_commit=commit,
            profile=cfg,
            worker_shards=shards,
            origin="agent_authored",
            model="GPT-6 (Codex)",
            model_revision=None,
            api_calls=0,
            api_retries=0,
            token_usage=None,
            task_documents={
                p.name: sha(p)
                for p in sorted((REPO / "docs/data").glob("dataset-*-v1.md"))
            },
            scripts={
                p.name: sha(p)
                for p in [
                    Path(__file__),
                    BASE / "blueprint_data.py",
                    HERE / "native.py",
                ]
            },
            schema_sha256=bp.digest(bp.BLUEPRINT_SCHEMA),
            checklist_sha256=sha(BASE / "dataset-quality-checklist-v1.json"),
            reviewer_profiles=["review_a", "review_b"],
            review_id_order="lexicographic, first and last 34",
            limits="Direct agent authorship. No remote API or raw call accounting. Source observations are privileged.",
        ),
    )
    write(
        meta / "final-double-check.json",
        dict(
            status="PENDING",
            reviewed=0,
            reason="After all repairs and re-review, use a fresh context and pin final bytes for every retained view.",
        ),
    )
    return report(dest, records, reviews, pilot_ids, repairs, proof)


def diff_suggestions(dest, records, repairs):
    """Standalone patch suggestions only. Replay in a temporary directory."""
    import difflib

    suggestions = []
    for fix in repairs:
        if (
            fix["review_stage"] != "pilot"
            or fix["issue"]["path"] != "/source_alignment/diff"
        ):
            continue
        k = fix["id"]
        r = records[k]
        require(r["format"] == "terraform" and not r["student"]["files"], k)
        src = (dest / "provenance" / r["source"] / "main.tf").read_bytes()
        target = r["reference_code"]["main.tf"].encode()
        lines = difflib.diff_bytes(
            difflib.unified_diff,
            src.splitlines(True),
            target.splitlines(True),
            b"a/main.tf",
            b"b/main.tf",
        )
        patch = b"".join(
            line if line.endswith(b"\n") else line + b"\n\\ No newline at end of file\n"
            for line in lines
        )
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "main.tf"
            write(path, src)
            subprocess.run(
                ["git", "apply", "--whitespace=nowarn", "-"],
                input=patch,
                cwd=tmp,
                check=True,
            )
            require(path.read_bytes() == target, k)
        suggestions.append(
            dict(
                id=k,
                source_sha256=digest(src),
                target_sha256=digest(target),
                proposed_diff=patch.decode(),
                replay="PASS",
                status="UNAPPLIED",
            )
        )
    jsonl(dest / "metadata/proposed-lineage-diffs.jsonl", suggestions)
    return len(suggestions)


def checklist_report(pilot):
    pending = {
        "SRC04": "Bank exclusions retained. External benchmark and derived code comparisons incomplete.",
        "R02": "Open repair list. Suggested diffs have no effect on frozen input bytes. Re-review changed revisions.",
        "R03": "Use a new context after all repairs.",
        "D01": "Groups provisional. Review semantic, translation and cross-format links before assigning splits.",
        "D02": "No splits assigned.",
        "D03": "Enforce exposed dev families and evaluation registry before splitting.",
        "D04": "Only aggregate pending coverage is available.",
        "F01": "Not frozen.",
        "F02": "VM package for private local handoff. No upload.",
        "F03": "Awaiting authorized publication and download verification.",
    }
    reported = {
        "D05": "Zero accepted and zero verified independent groups. Weak pilot diversity explicitly reported.",
        "R04": "Non-human review only. Original shards retained, native bindings audited independently.",
        "F04": "Partial review package. No trainable splits. Unapproved writer targets withheld.",
    }
    checks = []
    for template in CHECKLIST["checks"]:
        cid = template["id"]
        if cid in pending or cid in reported:
            status = "PENDING" if cid in pending else "PASS"
            reason = pending.get(cid) or reported[cid]
            evidence = ["metadata/dataset-audit.json", "metadata/repair-list.jsonl"]
        else:
            results = [
                next(check for check in v["checks"] if check["check_id"] == cid)
                for v in pilot
            ]
            counts = Counter(x["status"] for x in results)
            status = next(
                s for s in ["FAIL", "PENDING", "PASS", "NOT_APPLICABLE"] if counts[s]
            )
            reason = "Pilot record results " + dump(counts)
            evidence = ["metadata/case-review.jsonl"]
            if cid == "C06":
                status = "PASS"
                reason = "All ready projects have exact proof bindings. No native check applies to blocked or inspect-only rows."
                evidence = ["metadata/native-audit.json"]
        checks.append(
            dict(
                check_id=cid,
                status=status,
                reason=reason,
                applicable=status != "NOT_APPLICABLE",
                evidence=evidence,
            )
        )
    return checks


def report(dest, records, reviews, pilot_ids, repairs, proof):
    meta = dest / "metadata"
    pilot = [reviews[k] for k in sorted(pilot_ids)]
    new = [r for k, r in records.items() if k not in pilot_ids]
    notes = [
        reviews[r["id"]]["preliminary_review"]
        for r in new
        if "preliminary_review" in reviews[r["id"]]
    ]

    def counts(vs, key):
        return Counter(v[key] for v in vs)

    def decisions(vs):
        return {t: Counter(v["task_verdicts"][t]["status"] for v in vs) for t in TASKS}

    coverage = Counter()
    for r in records.values():
        typ = "+".join(
            sorted(
                {
                    row["type"]
                    for row in r["gold"]["resources"] + r["gold"]["observed_resources"]
                }
            )
        )
        coverage[
            (
                "pilot" if r["id"] in pilot_ids else "new",
                r["format"],
                r["language"],
                r["scenario"],
                typ,
                r["entry_point"],
                r["ready"],
            )
        ] += 1
    table(
        dest / "coverage.csv",
        [
            dict(
                batch=a,
                format=b,
                language=c,
                scenario=d,
                resource_combination=e,
                entry_point=f,
                ready=g,
                split="pending",
                count=n,
            )
            for (a, b, c, d, e, f, g), n in sorted(coverage.items())
        ],
    )
    suggested = diff_suggestions(dest, records, repairs)
    write(
        meta / "split-audit.json",
        dict(
            status="PENDING",
            assigned=0,
            preview_exposed=CHECKLIST["preview_exposed_families"],
            exclusions=["IaCGen", "IaC-Eval", "Multi-IaC-Eval"],
            verified_independent_groups=0,
            comparison="Source token-set Jaccard on requirements and code, repository, graph family and source fingerprint. Candidate links only. Semantic grouping and external exclusions pending.",
            membership={
                k: dict(
                    source=r["source"], family=r["family"], provisional=r["split_group"]
                )
                for k, r in records.items()
            },
        ),
    )
    summary = dict(
        status="PARTIAL_PENDING_REPAIR",
        training_ready=False,
        accepted=0,
        frozen=False,
        published=False,
        candidates=len(records),
        sources=len({r["source"] for r in records.values()}),
        pilot=dict(
            rows=len(pilot),
            original_pairs=sum(
                records[k]["origin"] == "original_pair" for k in pilot_ids
            ),
            code_only_sources=len(
                {
                    records[k]["source"]
                    for k in pilot_ids
                    if records[k]["format"] == "cloudformation"
                }
            ),
            provisional_groups=len({records[k]["split_group"] for k in pilot_ids}),
            covered_once=True,
            verdicts=counts(pilot, "verdict"),
            semantic=counts(pilot, "semantic_verdict"),
            views=decisions(pilot),
            issue_paths=Counter(i["path"] for v in pilot for i in v["issues"]),
            suggested_lineage_repairs=suggested,
            native_distinct=proof["distinct"],
            native_ready=proof["rows"],
            initial_native=proof["initial"],
        ),
        new=dict(
            rows=len(new),
            original_pairs=sum(r["origin"] == "original_pair" for r in new),
            translations=sum(r["origin"] == "translation" for r in new),
            source_families=len({r["family"] for r in new}),
            review_status=PENDING,
            preliminary_reviewed=len(notes),
            preliminary=counts(notes, "verdict"),
            preliminary_views=decisions(notes),
            ready_writer_withheld=sum(r["ready"] for r in new),
            clarification=sum(not r["ready"] for r in new),
            approved_code=0,
            native_checks=0,
        ),
        language_counts=counts(records.values(), "language"),
        format_counts=counts(records.values(), "format"),
        views={
            t: sum(t in r["task_view_hashes"] for r in records.values()) for t in TASKS
        },
        open_issues=len(repairs),
        pending=[
            "Repair or quarantine and re-review affected revisions",
            "Semantic approval and complete code projects for new pairs",
            "Fresh-context final double-check of every retained row and applicable view",
            "Rights and benchmark near-duplicates",
            "Group independence, coverage and split freeze",
            "Local private publication and download verification",
        ],
    )
    summary["new"]["reference_status_by_source"] = Counter(
        x["agent_audit"]["reference_status"]
        for x in rows(meta / "source-alignment.jsonl")[0].values()
        if x["id"].endswith("-en")
    )
    write(
        meta / "dataset-audit.json",
        dict(
            summary,
            check_scope="Pilot plus global release gates. New candidates remain pending.",
            checks=checklist_report(pilot),
        ),
    )
    a = summary["pilot"]
    n = summary["new"]
    md = f"""# Private AWS IaC review handoff

This partial snapshot contains {len(records)} pending or first-reviewed candidates. Zero are accepted. Training, benchmarking and release remain blocked.

## Pilot

Two separate agent contexts covered {len(pilot)} unique rows exactly once. First-pass verdicts were {a['verdicts']['PASS']} PASS and {a['verdicts']['FAIL']} FAIL including plan and provenance. Task semantics failed for {a['semantic']['FAIL']} rows. The detailed view decisions and original quotations are in review/ and metadata/case-review.jsonl. Inspect-only writer tasks are inapplicable. Every blocked writer target contains questions and no files.

The pilot has only {a['provisional_groups']} provisional groups from {a['original_pairs']} Terraform pairs and {a['code_only_sources']} code-only CloudFormation sources. Repeated output-name dialogues limit diversity. No independent group count has been established. Resource combinations in coverage.csv are descriptive only.

Native audit matched {proof['distinct']} distinct static proofs to {proof['rows']} ready rows. The initial sandbox failures are in metadata/initial-native/. The packaged retry evidence in metadata/native/ matches the pinned runner, tools and project bytes. See metadata/native-audit.json for coordinator bindings, including resolutions of pending reviewer C06 entries. No reruns or deployment. Native validity does not prove intent or runtime behavior.

See repairs.csv for path, quote and reason. The {suggested} proposed source-to-target diffs in metadata/proposed-lineage-diffs.jsonl replay byte-for-byte. They remain unapplied. Preserve old hashes, create a new revision for every repair and invalidate the earlier verdict. The pilot files in code/ are unapproved candidate targets.

## Additional pairs

The {n['original_pairs']} new verbatim English requests each have one Vietnamese translation. Their {n['source_families']} bank graph fingerprints remain provisional. Upstream request authorship may be synthetic. Only input/ and task inputs are student-visible. Source fragments and alignment notes are privileged. See provenance/ for immutable originals and declared licensing. The inventory text file adds a line terminator to the joined request fields.

All {n['rows']} new rows remain PENDING_REVIEW. Preliminary reviewers examined {len(notes)} rows. See preliminary_review inside each applicable review file. The {n['ready_writer_withheld']} intake-ready rows have no approved reference project. Their writer views are withheld. The other {n['clarification']} rows have clarification targets. No code from new sources was run. Source mismatches and missing context are documented in metadata/source-alignment.jsonl and metadata/source-context-audit.json.

## Gates

Only views/pending contains candidates. The integrated records link to hashes of the reviewed input, blueprint and task lines. Raw pilot records and worker shards remain separate from coordinator metadata. SHA-256 for JSONL records excludes the line feed. File hashes include all bytes. The content manifest excludes itself.

Complete repairs, semantic re-review and a fresh final double-check before grouping or freezing. Verify upstream grants, NOTICE and benchmark exclusions, including near duplicates. Preserve exposed preview-family restrictions. No human gold, final double-check, frozen split, upload or publication verification is claimed. Use only for private review.
"""
    write(dest / "README.md", md)
    write(meta / "dataset-audit.md", md)
    return summary


def verify_export(dest):
    meta = dest / "metadata"
    records, _ = rows(meta / "records.jsonl")
    reviews, review_hashes = rows(meta / "case-review.jsonl", "record_id")
    _, alignment_hashes = rows(meta / "source-alignment.jsonl")
    with (dest / "index.csv").open(encoding="utf-8-sig", newline="") as f:
        index = keyed(csv.DictReader(f))
    with (dest / "blueprint_summary.csv").open(encoding="utf-8-sig", newline="") as f:
        summary = keyed(csv.DictReader(f))
    require(
        set(records)
        == set(reviews)
        == set(alignment_hashes)
        == set(index)
        == set(summary),
        "round trip",
    )
    for k, r in records.items():
        require(not r["training_ready"] and r["split"] == "pending", k)
        require(
            r["review_sha256"] == review_hashes[k]
            and r["alignment_sha256"] == alignment_hashes[k],
            k,
        )
        require(read(dest / r["review"]) == reviews[k], k)
        for field, name in [("input", "student"), ("blueprint", "gold")]:
            require(
                read(dest / index[k][field]) == r[name]
                and sha(dest / r[field]) == reviews[k][field + "_sha256"],
                k,
            )
        if r["plan"]:
            require(read(dest / index[k]["plan"]) == r["implementation_plan"], k)
        require(tree(dest / "code" / k) == reviews[k]["reference_code_hashes"], k)
        require(
            tree(dest / "input" / k)
            == {n: digest(t) for n, t in r["student"]["files"].items()},
            k,
        )
        require(bool(r["code"]) == bool(r["plan"]) == bool(r["reference_code"]), k)
        require(not r["code"] or (dest / index[k]["code"]).is_dir(), k)
    for task in TASKS:
        data, hashes = rows(dest / f"views/pending/{task}.jsonl")
        require(
            hashes
            == {
                k: r["task_view_hashes"][task]
                for k, r in records.items()
                if task in r["task_view_hashes"]
            },
            task,
        )
        for k, v in data.items():
            validate_view(records[k], task, v)
        for split in ["train", "validation", "test"]:
            require((dest / f"views/{split}/{task}.jsonl").stat().st_size == 0, split)
    # The staging tree is built exclusively by write() and table(). No worker scripts or logs are copied recursively.
    for name in tree(dest):
        file = dest / name
        require(
            file.suffix in {".json", ".jsonl", ".csv", ".txt", ".md", ".yaml", ".tf"}
            and not file.is_symlink(),
            name,
        )
        require(
            not re.search(
                rb'(?i)(?:A(?:KI|SI)A[A-Z0-9]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|aws_secret_access_key\s*=\s*["\'][^"\']{30,}|Bearer [a-z0-9_.-]{25,})',
                file.read_bytes(),
            ),
            name,
        )


def package(cfg):
    _, _, out = output_root(cfg)
    destinations = [
        "dataset",
        out.name + ".zip",
        out.name + ".zip.sha256",
        "result.json",
    ]
    for name in destinations:
        require(not (out / name).exists() and not (out / name).is_symlink(), name)
    commit = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=REPO, text=True
    ).strip()
    require(
        not subprocess.check_output(
            [
                "git",
                "status",
                "--porcelain",
                "--",
                str(HERE),
                str(BASE / "blueprint_data.py"),
                str(BASE / "dataset-quality-checklist-v1.json"),
            ],
            cwd=REPO,
        ),
        "commit coordinator source before packaging",
    )
    with TemporaryDirectory(dir=out) as tmp:
        work = Path(tmp)
        dest = work / "dataset"
        report = assemble(cfg, dest, commit)
        verify_export(dest)
        content = tree(dest)
        write(dest / "metadata/content-manifest.json", content)
        actual = tree(dest)
        archive = work / destinations[1]
        with ZipFile(archive, "x", ZIP_DEFLATED) as z:
            for name in actual:
                z.write(dest / name, "dataset/" + name)
        with ZipFile(archive) as z:
            require(len(z.namelist()) == len(actual) and z.testzip() is None, archive)
            for name, h in actual.items():
                require(digest(z.read("dataset/" + name)) == h, name)
        write(work / destinations[2], sha(archive) + "  " + archive.name + "\n")
        manifests = [
            archive,
            dest / "index.csv",
            dest / "repairs.csv",
            *[
                dest / "metadata" / name
                for name in [
                    "content-manifest.json",
                    "dataset-audit.json",
                    "native-audit.json",
                    "records.jsonl",
                    "case-review.jsonl",
                    "source-alignment.jsonl",
                    "construction-recheck-manifest.json",
                    "repair-list.jsonl",
                ]
            ],
        ]
        write(
            work / "result.json",
            dict(
                report,
                source_commit=commit,
                pilot_commit=read(dest / "metadata/pilot-handoff.json")[
                    "source_commit"
                ],
                run=out.name,
                artifact_root=str(out),
                artifacts={
                    str(path.relative_to(work)): sha(path) for path in manifests
                },
                worker_shards=read(
                    dest / "metadata/construction-recheck-manifest.json"
                )["worker_shards"],
                verified_zip_files=len(actual),
                api_calls=0,
                token_usage=None,
                native_reruns=0,
                final_double_check="PENDING",
            ),
        )
        for name in destinations:
            (work / name).rename(out / name)
        print(out / "result.json", sha(out / "result.json"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument(
        "action", choices=["audit", "annotate_a", "annotate_b", "package"]
    )
    args = parser.parse_args()
    cfg = read(args.profile)
    require(
        sys.flags.optimize == 0, "run with assertions enabled for native tool hash pins"
    )
    if args.action == "audit":
        print(dump(inspect_pilot(cfg)[2]))
    elif args.action == "package":
        package(cfg)
    else:
        stage(cfg, args.action)


if __name__ == "__main__":
    main()
