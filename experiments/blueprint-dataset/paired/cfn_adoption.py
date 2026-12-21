"""Construct pending CFN baseline-adoption cases from real attached templates.

These are synthetic descendants of code-only sources, never new original NL
pairs or independent groups. User authority explicitly adopts all template
context. Source bytes stay unchanged; failed native checks withhold writers.
"""

import argparse
import copy
import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from importlib.metadata import version
from importlib.util import find_spec
from pathlib import Path
from zipfile import ZipFile


PROFILE = "magi.cfn-baseline-adoption.d02.1"
BANK_SHA = "e791a9d6d338c2e7eceadad2d2cc9ea4ad6881a63425dc28c200e343f951e3f8"
WHEEL_SHA = "d6fcce9b2bc368c4fb35b1d055eb787b538c9187bd4e8cc418dd942bbf79fe13"
WHEEL_URL = "https://files.pythonhosted.org/packages/6f/9a/f3d856f934022b66ac63bb11be3f0ec66187ea9250b67e8e1689766b08f7/cfn_lint-1.64.0-py3-none-any.whl"
MESSAGES = {
    "en": (
        "Create the AWS CloudFormation stack described by the attached template `{filename}`. "
        "Use the entire template as the accepted design. Preserve every resource and logical ID, "
        "all parameter definitions, defaults and constraints, conditions, mappings, outputs and other template context. "
        "Treat its declared parameters as deployment inputs. Return the complete template using the same notation "
        "and file name as the attachment. Do not add resources or parameters."
    ),
    "vi": (
        "Tạo stack AWS CloudFormation được mô tả trong template `{filename}` đính kèm. "
        "Tôi chấp nhận toàn bộ template này làm thiết kế. Giữ nguyên mọi resource và logical ID, "
        "toàn bộ định nghĩa, giá trị mặc định và ràng buộc của tham số, các condition, mapping, output và ngữ cảnh khác của template. "
        "Các tham số đã khai báo là đầu vào lúc triển khai. Trả về template đầy đủ, dùng cùng kiểu biểu diễn "
        "và tên file như bản đính kèm. Không thêm resource hoặc tham số."
    ),
}


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()


def sha(value):
    return hashlib.sha256(value).hexdigest()


def file_sha(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as handle:
        handle.write(encode(value) + b"\n")


def verify_lint_package(wheel):
    """A moved venv changes its console-script hash; verify actual package bytes."""
    if file_sha(wheel) != WHEEL_SHA:
        raise ValueError("Official cfn-lint wheel pin mismatch")
    spec = find_spec("cfnlint")
    if spec is None or spec.origin is None:
        raise ValueError("cfn-lint package is unavailable")
    installed = Path(spec.origin).resolve().parent.parent
    manifest = {}
    with ZipFile(wheel) as archive:
        for name in archive.namelist():
            if not name.startswith("cfnlint/") or name.endswith("/"):
                continue
            target = installed / name
            if target.is_symlink() or not target.resolve().is_relative_to(installed):
                raise ValueError("Unexpected installed package path")
            expected = sha(archive.read(name))
            if file_sha(target) != expected:
                raise ValueError("Installed cfn-lint file differs from official wheel: " + name)
            manifest[name] = expected
    if not manifest:
        raise ValueError("Official wheel has no package files")
    return manifest


def make(seed, observed, native_context, language):
    if seed["source_format"] != "cloudformation" or len(seed["files"]) != 1:
        raise ValueError("Expected one original CloudFormation template")
    filename, code = next(iter(seed["files"].items()))
    if Path(filename).is_absolute() or ".." in Path(filename).parts:
        raise ValueError("Invalid attachment path")
    message = MESSAGES[language].format(filename=filename)
    student = {"conversation": [{"role": "user", "source_id": "turn:0", "content": message}],
        "files": copy.deepcopy(seed["files"]), "file_sources": ["file:" + filename]}
    desired = copy.deepcopy(observed)
    for node in desired:
        node["operation"] = "create"
    constraints = copy.deepcopy(native_context)
    constraints["baseline_adoption"] = {
        "entire_template": True, "preserve_logical_ids": True,
        "preserve_parameter_definitions_defaults_and_constraints": True,
        "preserve_native_template_context": True, "additional_resources_or_parameters": False,
    }
    gold = {"version": "magi.aws-blueprint.v1", "cloud": "aws", "intent": "create",
        "output_format": "cloudformation", "region": None, "resources": desired,
        "observed_resources": copy.deepcopy(observed), "constraints": constraints,
        "questions": [], "conflicts": [], "proposals": [], "ready": True,
        "evidence": [
            {"path": pointer, "source": "turn:0", "quote": message}
            for pointer in ["/intent", "/cloud", "/output_format", "/resources", "/constraints/baseline_adoption"]
        ] + [{"path": pointer, "source": "file:" + filename, "quote": code}
            for pointer in ["/resources", "/observed_resources", "/constraints/template_context", "/constraints/resource_context"]]}
    parameters = native_context["template_context"].get("Parameters", {})
    plan = {"version": PROFILE, "bindings": {
        "template_file": filename, "logical_ids": [node["id"] for node in desired],
        "parameters": copy.deepcopy(parameters), "native_context": copy.deepcopy(native_context),
        "region": "Caller-selected deployment region; no fixed region was requested."},
        "decisions": [
            "The user accepts the actual attachment as the entire desired design; hidden source references are not used as authority.",
            "Preserve every logical ID, parameter definition/default and intrinsic expression; resources keep their original conditions.",
            "Return the unchanged complete template without introducing implementation helpers or new inputs."],
        "checks": [
            "Compare attachment bytes and emitted template bytes exactly.",
            "Check desired and observed nodes against the full parsed native template context.",
            "Run pinned cfn-lint; review semantics independently, repair if authorized, then use a fresh double-check context."],
        "deployment_prerequisites": "The caller supplies declared parameter values and any required CloudFormation capabilities. Live dependency availability and deployment are unverified.",
        "semantic_review": "PENDING", "training_ready": False}
    return {"id": seed["id"] + "-adopt-" + language, "source": seed["id"], "language": language,
        "origin": "synthetic_code_only_baseline_adoption", "scenario": "baseline_adoption",
        "lineage_group": "source:" + seed["id"], "source_sha256": sha(encode(seed)),
        "student": student, "gold": gold, "plan": plan, "files": copy.deepcopy(seed["files"]),
        "source_alignment": {"unmet_in_reference": [], "extra_in_reference": [], "patch": [],
            "reason": "The visible user explicitly adopts all original template context; the target retains the original bytes."},
        "review_status": "PENDING", "training_ready": False}


def lint_command():
    # Entry point in cfn_lint-1.64.0.dist-info/entry_points.txt.
    # -I excludes the project directory and user packages from imports.
    return [sys.executable, "-I", "-B", "-c",
            "import sys; sys.argv[0]='cfn-lint'; from cfnlint.runner import main; sys.exit(main())"]


def run(args):
    from expansion import CATALOGUE, inspect_cfn
    import blueprint_data as bp

    if os.geteuid() != 1000 or Path.home() != Path("/home/ubuntu"):
        raise ValueError("Run as the authorized VM user with its actual home")
    bank = args.bank.resolve(strict=True)
    args.output = args.output.resolve()
    args.cache = args.cache.resolve()
    if not args.output.is_relative_to(Path("/home/ubuntu/magi-dataset-artifacts")) or not args.cache.is_relative_to(Path("/tmp")):
        raise ValueError("Use VM artifact and temporary cache roots")
    if file_sha(bank / "content-manifest.json") != BANK_SHA:
        raise ValueError("Source bank manifest changed")
    for name, digest in json.loads((bank / "content-manifest.json").read_bytes()).items():
        path = bank / name
        if path.is_symlink() or not path.resolve().is_relative_to(bank) or file_sha(path) != digest:
            raise ValueError("Source file/hash mismatch")
    parser_versions = {name: version(name) for name in ["python-hcl2", "PyYAML", "jsonschema"]}
    if parser_versions != {"python-hcl2": "8.2.0", "PyYAML": "6.0.4", "jsonschema": "4.26.0"}:
        raise ValueError("Parser version mismatch")
    native_package_files = verify_lint_package(args.tool_wheel)
    lint = lint_command()
    lint_version = subprocess.check_output([*lint, "--version"], text=True).strip()
    if lint_version != "cfn-lint 1.64.0":
        raise ValueError("cfn-lint version mismatch")
    seeds = [seed for seed in map(json.loads, (bank / "seeds.jsonl").read_bytes().splitlines())
        if seed["source_format"] == "cloudformation"]
    if len(seeds) != 14:
        raise ValueError("This D02 batch expects the 14 original CFN seeds")
    compiled = []
    for seed in seeds:
        filename, code = next(iter(seed["files"].items()))
        if sha(code.encode()) != seed["provenance"]["source_code_sha256"]:
            raise ValueError("Original source provenance hash mismatch")
        observed, native_context = inspect_cfn(code)
        pair = [make(seed, observed, native_context, language) for language in ["en", "vi"]]
        for row in pair:
            bp.validate_blueprint(row["gold"], row["student"]["conversation"], row["student"]["files"])
        compiled.append((seed, pair))
    args.output.mkdir(parents=True, exist_ok=False)
    args.cache.mkdir(parents=True, exist_ok=False)
    empty = args.cache / "empty-aws-config"
    empty.write_text("")
    empty.chmod(0o600)
    env = {key: value for key, value in os.environ.items() if not key.startswith(("AWS_", "TF_", "HCP_", "TFC_"))}
    env.update(AWS_SHARED_CREDENTIALS_FILE=str(empty), AWS_CONFIG_FILE=str(empty), AWS_EC2_METADATA_DISABLED="true")
    profile = {"version": PROFILE, "source_bank_manifest_sha256": BANK_SHA,
        "parent_catalogue_sha256": sha(encode(CATALOGUE)), "script_sha256": file_sha(Path(__file__)),
        "lint_module_sha256": native_package_files["cfnlint/runner/__init__.py"], "lint_version": lint_version,
        "driver_interpreter_sha256": file_sha(Path(sys.executable)), "parser_versions": parser_versions,
        "official_wheel_url": WHEEL_URL, "official_wheel_sha256": WHEEL_SHA,
        "package_files_sha256": sha(encode(native_package_files)),
        "scope": "Static lint only. No application code or AWS API operation is executed.",
        "real_home_preserved": True, "semantic_review": "PENDING", "training_ready": False}
    save(args.output / "profile.json", profile)
    save(args.output / "native-tool-package-files.json", native_package_files)
    records, outcomes = [], []
    for seed, pair in compiled:
        sid = seed["id"]
        project = args.output / "native-project" / sid
        project.mkdir(parents=True)
        filename, code = next(iter(seed["files"].items()))
        target = project / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(code.encode())
        command = [*lint, "--format", "json", filename]
        started = datetime.now(UTC).isoformat()
        proc = subprocess.run(command, cwd=project, env=env, capture_output=True, timeout=120, check=False)
        context = {"profile_sha256": sha(encode(profile)), "project_sha256": {filename: sha(code.encode())},
            "source_sha256": sha(encode(seed)), "rows": {row["id"]: {
                "student_sha256": sha(encode(row["student"])), "blueprint_sha256": sha(encode(row["gold"])),
                "plan_sha256": sha(encode(row["plan"]))} for row in pair}}
        status = "PASS" if proc.returncode == 0 else "FAIL"
        proof = {"status": status, "context": context, "context_sha256": sha(encode(context)),
            "command": command, "exit": proc.returncode,
            "stdout": proc.stdout.decode(errors="replace"), "stderr": proc.stderr.decode(errors="replace"),
            "stdout_sha256": sha(proc.stdout), "stderr_sha256": sha(proc.stderr),
            "started": started, "finished": datetime.now(UTC).isoformat(), "semantic_review": "PENDING"}
        proof_path = args.output / "native" / (sid + ".json")
        save(proof_path, proof)
        outcomes.append({"source": sid, "status": status})
        for row in pair:
            row.update(native_proof="native/" + sid + ".json", native_proof_sha256=file_sha(proof_path), native_status=status)
            row["views"] = {"requirements_to_blueprint": {"id": row["id"], "input": row["student"], "target": row["gold"]}}
            if status == "PASS":
                code_target = {"status": "ready", "files": row["files"]}
                row["views"].update(requirements_to_code={"id": row["id"], "input": row["student"], "target": code_target},
                    blueprint_to_code={"id": row["id"], "input": {"blueprint": row["gold"], "files": row["student"]["files"]}, "target": code_target})
                code_path = args.output / "code" / row["id"] / filename
                code_path.parent.mkdir(parents=True, exist_ok=True)
                code_path.write_bytes(code.encode())
            else:
                row["withheld_generation"] = "Original adopted template did not pass the pinned native profile; not a missing user requirement."
                row["quarantined_files_sha256"] = sha(encode(row["files"]))
                row["files"] = {}
            records.append(row)
            save(args.output / "input" / (row["id"] + ".json"), row["student"])
            save(args.output / "blueprint" / (row["id"] + ".json"), row["gold"])
            save(args.output / "plan" / (row["id"] + ".json"), row["plan"])
        print(json.dumps({"source": sid, "native": status, "synthetic_rows": 2, "semantic_review": "PENDING"}), flush=True)
    if verify_lint_package(args.tool_wheel) != native_package_files:
        raise ValueError("Native package changed during this run")
    (args.output / "records.jsonl").write_bytes(b"".join(encode(row) + b"\n" for row in records))
    save(args.output / "summary.json", {"version": PROFILE, "sources": len(seeds), "candidates": len(records),
        "native_pass_projects": sum(item["status"] == "PASS" for item in outcomes), "native_outcomes": outcomes,
        "additional_independent_groups": 0, "model_api_calls": 0, "semantic_review": "PENDING", "training_ready": False})
    manifest = {str(path.relative_to(args.output)): file_sha(path) for path in args.output.rglob("*") if path.is_file()}
    save(args.output / "content-manifest.json", manifest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ["bank", "output", "cache", "tool-wheel"]:
        parser.add_argument("--" + name, type=Path, required=True)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
