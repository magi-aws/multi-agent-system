"""Measure label fidelity and validate distinct Terraform module shapes serially."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from ..blueprint_contract import PROPERTIES
from ..blueprint_render import Plan, Question
from ..blueprint_review import compare
from ..hcl import render_hcl
from ..providers import AgentError
from ..terraform_cli import TerraformCLI, INIT_ARGS, VALIDATE_ARGS


def shape(x):
    if isinstance(x, dict):
        return tuple((k, shape(v)) for k, v in sorted(x.items()))
    if isinstance(x, list):
        return tuple(map(shape, x))
    if isinstance(x, str) and not x.startswith("${") and x not in (
            "Enabled", "Suspended", "Disabled", "AES256", "aws:kms", "ingress", "egress", "tcp", "udp",
            "PROVISIONED", "PAY_PER_REQUEST", "private", "public"):
        return "string"
    return x


def validate(batches, cli):
    """Initialize the same eight local module slots once. Never use a remote registry."""
    if not batches:
        return
    if not cli:
        raise RuntimeError("Terraform binary, provider mirror and lock file required")
    # Share the identical AWS provider block through inheritance. Running eight
    # provider instances for each validate is expensive on a small machine.
    groups = defaultdict(list)
    for ids, source in batches:
        settings, provider, body = source.split("\n\n", 2)
        if not provider.startswith('provider "aws" {'):
            raise ValueError("Expected the rendered AWS provider block")
        groups[provider].append((ids, settings + "\n\n" + body))
    with TemporaryDirectory(dir=".") as tmp:
        tmp = str(Path(tmp).resolve())
        root = Path(tmp)
        (root / ".terraform.lock.hcl").write_text(cli.lock)
        config = root / "terraform.rc"
        config.write_text('disable_checkpoint = true\nprovider_installation {\n filesystem_mirror {\n path = '
                          + json.dumps(str(cli.mirror)) + '\n }\n}\n')
        env = dict(HOME=tmp, PATH=os.defpath, TF_CLI_CONFIG_FILE=str(config), AWS_EC2_METADATA_DISABLED="true",
                   TF_IN_AUTOMATION="1", GOMAXPROCS="2")
        slots = [root / str(i) for i in range(8)]
        for folder in slots:
            folder.mkdir()
        modules = "".join(f'module "m{i}" {{ source = "./{i}" }}\n' for i in range(8))
        (root / "main.tf").write_text(modules)

        def run(args):
            return subprocess.run([cli.executable, *args], cwd=root, env=env, capture_output=True, text=True, timeout=90)

        def batch_check(batch):
            for i, folder in enumerate(slots):
                (folder / "main.tf").write_text(batch[i][1] if i < len(batch) else "")
            result = run(VALIDATE_ARGS)
            data = json.loads(result.stdout)
            if not data["valid"]:
                print(str(data["diagnostics"])[:450], file=sys.stderr, flush=True)
            if data["valid"] and not result.returncode and not data["error_count"]:
                for ids, _ in batch:
                    yield ids, []
            elif len(batch) == 1:
                errors = [d for d in data["diagnostics"] if d["severity"] == "error"]
                yield batch[0][0], errors or ["terraform validate failed"]
            else:
                half = len(batch) // 2
                yield from batch_check(batch[:half])
                yield from batch_check(batch[half:])

        (slots[0] / "main.tf").write_text(batches[0][1])
        init = run(INIT_ARGS)
        if init.returncode:
            raise RuntimeError(init.stderr)
        done = 0
        for provider, entries in groups.items():
            (root / "main.tf").write_text(modules + provider + "\n")
            for i in range(0, len(entries), 8):
                batch = entries[i:i+8]
                yield from batch_check(batch)
                done += len(batch)
                print(f"Validated {done}/{len(batches)} shapes", file=sys.stderr, flush=True)


def render_labels(path):
    counts = Counter(supported_refused=0, mismatch=0, invalid=0)
    by_type = defaultdict(Counter)
    shapes = {}
    misses = {}
    for line in Path(path).read_text().splitlines():
        record = json.loads(line)
        b = record["blueprint"]
        types = {r["type"] for r in b["resources"]}
        supported = types <= PROPERTIES.keys()
        counts["total"] += 1
        counts["supported"] += supported
        answers = []
        ident = record["id"]
        while True:
            try:
                plan = Plan(b, answers)
                source = render_hcl(plan.compile())
                parsed, errors = compare(b, source, plan.additions, plan.deferred)
                # Parts left for the person to decide are disclosed, so count them apart.
                if plan.deferred and not errors:
                    misses[ident] = ["deferred " + name for name in plan.deferred]
                    counts["deferred"] += 1
                elif errors:
                    misses[ident] = errors
                    counts["mismatch"] += 1
                else:
                    counts["matched"] += 1
                shapes.setdefault(shape(parsed), ([], source))[0].append(ident)
                outcome = "built"
                break
            except Question as q:
                answers.append(dict(question_id=q.question["id"], value=next(
                    c["value"] for c in q.question["options"] if c.get("recommended"))))
            except AgentError as exc:
                misses[ident] = str(exc)
                outcome = "refused"
                if supported:
                    counts["supported_refused"] += 1
                break
        for counter in [counts, *(by_type[t] for t in types)]:
            counter[outcome] += 1
            counter["question"] += bool(answers)
            counter["initial_" + ("question" if answers else outcome)] += 1
    batches = list(shapes.values())
    counts["shapes"] = len(batches)
    print(json.dumps(counts), file=sys.stderr, flush=True)
    return dict(counts=counts, by_type=by_type, misses=misses), batches


def measure(report, batches, checks):
    counts, misses = report["counts"], report["misses"]
    for ids, diagnostics in checks:
        if diagnostics:
            for ident in ids:
                misses.setdefault(ident, []).extend(diagnostics)
            counts["invalid"] += len(ids)
        else:
            counts["valid_shapes"] += 1
            counts["validated_by_shape"] += len(ids)
    representatives = {sha256(source.encode()).hexdigest(): ids for ids, source in batches}
    return dict(report, representatives=representatives)


def main(path):
    report, batches = render_labels(path)
    checks = validate(batches, TerraformCLI.configured())
    print(json.dumps(measure(report, batches, checks), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1])
