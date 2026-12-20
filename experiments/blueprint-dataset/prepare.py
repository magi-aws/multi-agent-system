"""Create an allowlisted private Kaggle source-collection notebook and dataset."""

import argparse
import hashlib
import json
import shutil
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def write_json(path, value):
    with path.open("x") as stream:
        stream.write(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def build(output: Path, owner: str, per_format: int):
    dataset = output / "dataset"
    kernel = output / "kernel"
    dataset.mkdir(parents=True, exist_ok=False)
    kernel.mkdir()
    for name in ("blueprint_data.py", "collect.py"):
        shutil.copyfile(HERE / name, dataset / name)
    shutil.copyfile(ROOT / "LICENSE", dataset / "LICENSE.txt")
    manifest = {
        "schema": "magi.blueprint-collection-input.v1",
        "stage": "collect_code_seeds",
        "per_format": per_format,
        "sources": {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in dataset.iterdir()
        },
        "no_credentials_or_private_user_data": True,
    }
    write_json(dataset / "collection-input-manifest.json", manifest)
    dataset_id = f"{owner}/magi-aws-blueprint-tools-20261219"
    write_json(
        dataset / "dataset-metadata.json",
        {
            "id": dataset_id,
            "title": "MAGI AWS blueprint tools 20261219",
            "licenses": [{"name": "other"}],
            "description": "Private source collection code, MIT. Source URLs are pinned in collector. No credentials, private user inputs, training labels or dataset rows uploaded. See LICENSE.txt.",
        },
    )
    code = """import hashlib,json,os,subprocess,sys
from pathlib import Path
subprocess.check_call([sys.executable,'-m','pip','install','--quiet','--disable-pip-version-check','python-hcl2==8.2.0','PyYAML==6.0.4','jsonschema==4.26.0'])
found=list(Path('/kaggle/input').rglob('collection-input-manifest.json'))
if len(found)!=1: raise ValueError('Expected one blueprint source dataset')
root=found[0].parent
manifest=json.loads(found[0].read_text())
for name,expected in manifest['sources'].items():
    if hashlib.sha256((root/name).read_bytes()).hexdigest()!=expected: raise ValueError('Source checksum mismatch')
os.environ['PYTHONPATH']=str(root)
subprocess.check_call([sys.executable,str(root/'collect.py'),'--output','/kaggle/working/code-seeds','--per-format',str(manifest['per_format'])])
"""
    write_json(
        kernel / "collect.ipynb",
        {
            "nbformat": 4,
            "nbformat_minor": 5,
            "metadata": {
                "kernelspec": {
                    "display_name": "Python 3",
                    "language": "python",
                    "name": "python3",
                }
            },
            "cells": [
                {
                    "cell_type": "markdown",
                    "metadata": {},
                    "source": [
                        "# MAGI AWS blueprint code seeds\nPrivate, pinned source collection. No source execution, training or API credentials."
                    ],
                },
                {
                    "cell_type": "code",
                    "metadata": {},
                    "execution_count": None,
                    "outputs": [],
                    "source": code.splitlines(keepends=True),
                },
            ],
        },
    )
    write_json(
        kernel / "kernel-metadata.json",
        {
            "id": f"{owner}/magi-aws-blueprint-sources-20261219",
            "title": "MAGI AWS blueprint sources 20261219",
            "code_file": "collect.ipynb",
            "language": "python",
            "kernel_type": "notebook",
            "is_private": True,
            "enable_gpu": False,
            "enable_internet": True,
            "dataset_sources": [dataset_id],
            "competition_sources": [],
            "kernel_sources": [],
            "model_sources": [],
        },
    )
    return {
        "dataset": dataset_id,
        "kernel": f"{owner}/magi-aws-blueprint-sources-20261219",
        "sources": len(manifest["sources"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--owner", default="phanmnhtn")
    parser.add_argument("--per-format", type=int, default=16)
    parser.add_argument("--stage", choices=["collect", "label"], default="collect")
    parser.add_argument(
        "--pipeline",
        action="store_true",
        help="Run composed pilot then full corpus only if the pilot gates pass",
    )
    parser.add_argument("--seeds", type=Path)
    parser.add_argument("--seed-limit", type=int, default=4)
    parser.add_argument("--max-calls", type=int, default=16)
    parser.add_argument(
        "--scenarios", nargs="+", default=["complete_request", "missing_detail"]
    )
    args = parser.parse_args()
    if args.stage == "label":
        if not args.seeds:
            parser.error("--seeds is required for the label stage")
        result = build_label(
            args.output,
            args.owner,
            args.seeds,
            seed_limit=args.seed_limit,
            max_calls=args.max_calls,
            scenarios=args.scenarios,
            pipeline=args.pipeline,
        )
    else:
        result = build(args.output, args.owner, args.per_format)
    print(json.dumps(result))


def build_label(
    output: Path,
    owner: str,
    seeds: Path,
    *,
    seed_limit=4,
    max_calls=16,
    scenarios=None,
    pipeline=False,
):
    scenarios = scenarios or ["complete_request", "missing_detail"]
    if seed_limit < 1 or len(scenarios) * 2 * seed_limit > max_calls:
        raise ValueError("Planned label batch exceeds explicit call budget")
    dataset, kernel = output / "dataset", output / "kernel"
    dataset.mkdir(parents=True, exist_ok=False)
    kernel.mkdir()
    paths = [
        HERE / "blueprint_data.py",
        HERE / "collect.py",
        HERE / "label.py",
        HERE / "review.py",
        HERE / "supervision.py",
        HERE / "run_pipeline.py",
        HERE / "targets.py",
        HERE / "bridge.py",
        HERE / "native_validate.py",
        HERE / "audit.py",
        HERE / "prompts/intake-label-v1.md",
        HERE / "prompts/review-label-v1.md",
        HERE / "prompts/compose-request-v2.md",
    ]
    hashes = {
        str(path.relative_to(HERE)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in paths
    }
    with zipfile.ZipFile(
        dataset / "blueprint-label-code.zip", "x", zipfile.ZIP_DEFLATED
    ) as archive:
        for path in paths:
            if path.is_symlink():
                raise ValueError("Source symlinks are not allowed")
            archive.write(path, path.relative_to(HERE).as_posix())
    for path in seeds.iterdir():
        if path.is_file() and path.name in {
            "seeds.jsonl",
            "LICENSE.txt",
            "NOTICE.txt",
            "collection-manifest.json",
            "benchmark-exclusions.json",
            "terraform-collection.json",
            "cloudformation-collection.json",
        }:
            shutil.copyfile(path, dataset / path.name)
    shutil.copyfile(ROOT / "LICENSE", dataset / "TOOLS-LICENSE.txt")
    manifest = {
        "schema": "magi.blueprint-label-input.v1",
        "source_hashes": hashes,
        "seed_sha256": hashlib.sha256(
            (dataset / "seeds.jsonl").read_bytes()
        ).hexdigest(),
        "seed_limit": seed_limit,
        "scenarios": scenarios,
        "languages": ["vi", "en"],
        "max_calls": max_calls,
        "model": "deepseek-flash",
        "review_model": "deepseek-v4-pro",
        "secret_label": "DEEPSEEK_API_KEY",
        "no_credential_uploaded": True,
        "runtime_packages": {
            "python-hcl2": "8.2.0",
            "PyYAML": "6.0.4",
            "jsonschema": "4.26.0",
            "cfn-lint": "1.64.0",
        },
        "run_corpus_pipeline": pipeline,
        "pipeline_limits": {
            "pilot_seeds": 4,
            "full_seeds": 32,
            "min_structural_fraction": 0.90,
            "min_review_fraction": 0.70,
            "max_logical_label_calls": 504,
            "max_logical_review_calls": 504,
            "max_http_attempts_per_logical_call": 3,
        },
    }
    write_json(dataset / "label-input-manifest.json", manifest)
    expected_manifest_sha256 = hashlib.sha256(
        (dataset / "label-input-manifest.json").read_bytes()
    ).hexdigest()
    dataset_id = f"{owner}/magi-aws-blueprint-label-input-20261219"
    write_json(
        dataset / "dataset-metadata.json",
        {
            "id": dataset_id,
            "title": "MAGI AWS blueprint label input 20261219",
            "licenses": [{"name": "other"}],
            "description": "Private code seeds and MIT labelling tools. Pinned source provenance/licensing is retained per seed; CloudFormation Apache-2.0 LICENSE/NOTICE included. Terraform seeds retain dataset CC-BY-4.0 and declared per-source MIT/Apache-2.0 terms; not a public redistribution grant. No secrets or user data.",
        },
    )
    code = """import hashlib,json,os,subprocess,sys,zipfile
from pathlib import Path
from kaggle_secrets import UserSecretsClient
try:
    available=bool(UserSecretsClient().get_secret('DEEPSEEK_API_KEY'))
except Exception:
    available=False
print(json.dumps({'deepseek_secret_available':available}),flush=True)
if not available: raise RuntimeError('Enable DEEPSEEK_API_KEY in Kaggle Secrets for this notebook')
subprocess.check_call([sys.executable,'-m','pip','install','--quiet','--disable-pip-version-check','python-hcl2==8.2.0','PyYAML==6.0.4','jsonschema==4.26.0','cfn-lint==1.64.0'])
found=list(Path('/kaggle/input').rglob('label-input-manifest.json'))
if len(found)!=1: raise ValueError('Expected one label input dataset')
root=found[0].parent
if hashlib.sha256(found[0].read_bytes()).hexdigest()!='__EXPECTED_LABEL_MANIFEST_SHA256__': raise ValueError('Wrong input dataset version; attach the version matching this notebook before running')
manifest=json.loads(found[0].read_text())
if hashlib.sha256((root/'seeds.jsonl').read_bytes()).hexdigest()!=manifest['seed_sha256']: raise ValueError('Seed hash mismatch')
destination=Path('/kaggle/working/label-code')
destination.mkdir()
bundle=root/'blueprint-label-code.zip'
if bundle.exists():
    with zipfile.ZipFile(bundle) as archive:
        if set(archive.namelist())!=set(manifest['source_hashes']): raise ValueError('Unexpected code entries')
        for name,expected in manifest['source_hashes'].items():
            target=(destination/name).resolve()
            if not target.is_relative_to(destination.resolve()): raise ValueError('Unsafe code path')
            payload=archive.read(name)
            if hashlib.sha256(payload).hexdigest()!=expected: raise ValueError('Code hash mismatch')
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(payload)
else:
    candidates=list(root.rglob('label.py'))
    if len(candidates)!=1: raise ValueError('Cannot locate expanded label code')
    source=candidates[0].parent
    for name,expected in manifest['source_hashes'].items():
        payload=(source/name).read_bytes()
        if hashlib.sha256(payload).hexdigest()!=expected: raise ValueError('Expanded code hash mismatch')
        target=destination/name
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(payload)
os.environ['PYTHONPATH']=str(destination)
if manifest.get('run_corpus_pipeline'):
    limits=manifest['pipeline_limits']
    result=Path('/kaggle/temp/blueprint-corpus')
    try:
        subprocess.check_call([sys.executable,str(destination/'run_pipeline.py'),'--seeds',str(root/'seeds.jsonl'),'--output',str(result),'--pilot-seeds',str(limits['pilot_seeds']),'--full-seeds',str(limits['full_seeds']),'--min-structural-fraction',str(limits['min_structural_fraction']),'--min-review-fraction',str(limits['min_review_fraction']),'--teacher-model',manifest['model'],'--review-model',manifest['review_model']])
    finally:
        with zipfile.ZipFile('/kaggle/working/blueprint-corpus.zip','x',zipfile.ZIP_DEFLATED) as archive:
            if result.exists():
                for path in sorted(result.rglob('*')):
                    if path.is_file(): archive.write(path,Path('blueprint-corpus')/path.relative_to(result))
            for name in manifest['source_hashes']:
                archive.write(destination/name,Path('source-snapshot')/name)
            for name in ['label-input-manifest.json','collection-manifest.json','benchmark-exclusions.json','seeds.jsonl','LICENSE.txt','NOTICE.txt','TOOLS-LICENSE.txt']:
                if (root/name).is_file(): archive.write(root/name,Path('input-provenance')/name)
else:
    subprocess.check_call([sys.executable,str(destination/'label.py'),'--seeds',str(root/'seeds.jsonl'),'--output','/kaggle/working/blueprint-labels-pilot','--seed-limit',str(manifest['seed_limit']),'--model',manifest['model'],'--max-calls',str(manifest['max_calls']),'--scenarios',*manifest['scenarios'],'--languages',*manifest['languages']])
    subprocess.check_call([sys.executable,str(destination/'review.py'),'--examples','/kaggle/working/blueprint-labels-pilot/examples.jsonl','--output','/kaggle/working/blueprint-label-review-pilot','--model',manifest['review_model'],'--max-calls',str(manifest['max_calls'])])
"""
    code = code.replace("__EXPECTED_LABEL_MANIFEST_SHA256__", expected_manifest_sha256)
    write_json(
        kernel / "blueprint-dataset.ipynb",
        {
            "nbformat": 4,
            "nbformat_minor": 5,
            "metadata": {
                "kernelspec": {
                    "display_name": "Python 3",
                    "language": "python",
                    "name": "python3",
                }
            },
            "cells": [
                {
                    "cell_type": "markdown",
                    "metadata": {},
                    "source": [
                        "# MAGI AWS Blueprint: composed corpus v3 + native checks\nPrivate CPU job, fixed blueprint labels, seven conversation scenarios, Vietnamese/English, paired Terraform HCL/CloudFormation projects. Bounded pilot → corpus → automated review; final dataset review remains required. Keep DEEPSEEK_API_KEY enabled through Kaggle Secrets. No model benchmark or training in this notebook.\nInput manifest SHA256: "
                        + expected_manifest_sha256
                    ],
                },
                {
                    "cell_type": "code",
                    "metadata": {},
                    "execution_count": None,
                    "outputs": [],
                    "source": code.splitlines(keepends=True),
                },
            ],
        },
    )
    write_json(
        kernel / "kernel-metadata.json",
        {
            "id": f"{owner}/magi-aws-blueprint-dataset-20261219",
            "title": "MAGI AWS blueprint dataset 20261219",
            "code_file": "blueprint-dataset.ipynb",
            "language": "python",
            "kernel_type": "notebook",
            "is_private": True,
            "enable_gpu": False,
            "enable_internet": True,
            "dataset_sources": [dataset_id],
            "competition_sources": [],
            "kernel_sources": [],
            "model_sources": [],
        },
    )
    # A separate CPU job checks native fixtures through the CLI, with no Secrets
    # access or LLM calls. The label notebook still uses the authorized UI grant.
    native_kernel = output / "native-kernel"
    native_kernel.mkdir()
    notebook = json.loads((kernel / "blueprint-dataset.ipynb").read_text())
    native_code = (
        "import hashlib,json,os,subprocess,sys,zipfile\nfrom pathlib import Path\n"
        + code[
            code.index("subprocess.check_call([sys.executable,'-m','pip'") : code.index(
                "if manifest.get('run_corpus_pipeline'):"
            )
        ]
    )
    native_code += """result=Path('/kaggle/temp/blueprint-native-preflight')
try:
    subprocess.check_call([sys.executable,str(destination/'run_pipeline.py'),'--seeds',str(root/'seeds.jsonl'),'--output',str(result),'--native-only'])
finally:
    with zipfile.ZipFile('/kaggle/working/native-preflight.zip','x',zipfile.ZIP_DEFLATED) as archive:
        if result.exists():
            for path in sorted(result.rglob('*')):
                if path.is_file(): archive.write(path,Path('native-preflight')/path.relative_to(result))
        archive.write(root/'label-input-manifest.json','input-manifest.json')
"""
    assert "UserSecretsClient" not in native_code
    compile(native_code, "native-preflight.ipynb", "exec")
    notebook["cells"][0]["source"] = [
        "# MAGI AWS native fixture preflight\nCPU-only static validation. No LLM generation, model benchmark or training.\nInput manifest SHA256: "
        + expected_manifest_sha256
    ]
    notebook["cells"][1]["source"] = native_code.splitlines(keepends=True)
    write_json(native_kernel / "native-preflight.ipynb", notebook)
    metadata = json.loads((kernel / "kernel-metadata.json").read_text())
    metadata.update(
        id=f"{owner}/magi-aws-blueprint-native-checks-20261220",
        title="MAGI AWS blueprint native checks 20261220",
        code_file="native-preflight.ipynb",
    )
    write_json(native_kernel / "kernel-metadata.json", metadata)
    return {
        "dataset": dataset_id,
        "kernel": f"{owner}/magi-aws-blueprint-dataset-20261219",
        "planned_teacher_calls_upper_bound": 504
        if pipeline
        else len(scenarios) * 2 * seed_limit,
        "max_review_calls": 504 if pipeline else len(scenarios) * 2 * seed_limit,
    }


if __name__ == "__main__":
    main()
