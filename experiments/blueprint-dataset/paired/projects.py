import csv, json, os, re, sys
from pathlib import Path
from labels import pairs
from native import filehash, fmt, check, tools, sha

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import blueprint_data as bp

bank = Path("/home/ubuntu/magi-dataset-input/source-bank")
run_name = os.environ.get("MAGI_CREATOR_RUN", "")
if not re.fullmatch(r"creator-[A-Za-z0-9_-]+", run_name):
    raise RuntimeError("Set MAGI_CREATOR_RUN to a fresh creator- prefixed run name")
job = Path("/home/ubuntu/magi-dataset-artifacts") / run_name
if job.is_symlink() or (job / "ready-for-review.json").exists():
    raise RuntimeError("Refusing redirected or sealed creator job")
manifest = bank / "content-manifest.json"
assert (
    filehash(manifest)
    == "e791a9d6d338c2e7eceadad2d2cc9ea4ad6881a63425dc28c200e343f951e3f8"
)
for path, h in json.loads(manifest.read_text()).items():
    assert filehash(bank / path) == h
index = list(csv.DictReader(open(bank / "index.csv", encoding="utf-8-sig")))
seeds = {s["id"]: s for s in map(json.loads, open(bank / "seeds.jsonl"))}


def dump(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True)


def save(p, x, exclusive=False):
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("x" if exclusive else "w") as f:
        f.write(x if isinstance(x, str) else dump(x) + "\n")


def project(i, variables):
    row = index[i]
    s = seeds[row["id"]]
    [(name, raw)] = s["files"].items()
    assert (
        raw == (bank / row["code_path"] / name).read_text()
        if (bank / row["code_path"]).is_dir()
        else raw == (bank / "code" / s["id"] / name).read_text()
    )
    fmtname = s["source_format"]
    resources = bp.read_source(raw, fmtname)["resources"]
    assert resources == s["source_graph"]["resources"] and len(resources) == 1
    if fmtname == "cloudformation":
        return (
            name,
            raw,
            raw.replace(
                "      RoleName:",
                "      Description: Managed by Platform\n      RoleName:",
            ),
        )
    assert (
        row["input_text"]
        == s["source_request"]["instruction"] + "\n\n" + s["source_request"]["input"]
    )
    assert (bank / row["input_path"]).read_text().rstrip() == row["input_text"].rstrip()
    types = {
        "tags": "map(string)",
        "cloudwatch_logs_retention": "number",
        "cloudwatch_logs_export": "bool",
    }
    code = """terraform {
  required_providers {
    aws = {
      source = "hashicorp/aws"
      version = "= 6.36.0"
    }
  }
}
"""
    for var in variables.split():
        code += 'variable "' + var + '" { type = ' + types.get(var, "string") + " }\n"
    if i == 50:
        raw = raw.replace('  version = "2.65.0"', "")
    if i == 6:
        raw = raw.replace("var.cidr", '"10.0.0.0/16"').replace(
            'variable "cidr" {\n  default = "10.0.0.0/16"\n}', ""
        )
    base = fmt(code + raw + "\n")
    return (
        name,
        base,
        fmt(base + '\noutput "infra_id" { value = ' + resources[0]["id"] + ".id }\n"),
    )


cases = pairs + [
    (64, "", "", "StackSet admin role"),
    (65, "", "", "StackSet execution role"),
]
if __name__ == "__main__":
    profile = tools()
    for i, v, *_ in cases:
        name, base, edit = project(i, v)
        proof = {}
        for kind, code in [("base", base), ("edit", edit)]:
            if i >= 64 and kind == "base":
                continue
            proof[kind] = check(name, code)
            print(i, kind, proof[kind]["status"], flush=True)
        path = job / f"native-v2/{i}.json"
        save(path, dict(profile=profile, proof=proof), True)
        save(
            job / "progress-v2.json",
            dict(phase="native", last=i, checkpoint=filehash(path)),
        )
