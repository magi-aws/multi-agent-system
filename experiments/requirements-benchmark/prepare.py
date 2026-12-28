"""Allowlisted private Kaggle baseline build; gold specs and credentials stay on host."""

import argparse
import hashlib
import json
import shutil
import zipfile
from pathlib import Path

from iac_agent.evaluation.requirements import dataset_hash, load_cases, select_cases
from iac_agent.requirements.runtime import legacy_prompt

ROOT = Path(__file__).resolve().parents[2]


def build(output, owner, slug, cases_path=None, method="baseline", max_seconds=480):
    dataset = output / "dataset"
    dataset.mkdir(parents=True, exist_ok=False)
    kernel = output / "kernel"
    kernel.mkdir()
    cases_path = cases_path or ROOT / "eval/requirements/cases.json"
    cases = select_cases(load_cases(cases_path), 10)
    (dataset / "inputs.json").write_text(
        json.dumps(
            [
                {key: case[key] for key in ("id", "user_prompt", "history")}
                for case in cases
            ],
            ensure_ascii=False,
            indent=2,
        )
        + "\n"
    )
    (dataset / "legacy-app-v1.md").write_text(legacy_prompt())
    shutil.copyfile(ROOT / "LICENSE", dataset / "LICENSE.txt")
    helpers = [
        "run.py",
        "local_model.py",
        "harness.py",
        "prompting.py",
        "legacy-app-v1.md",
        "inputs.json",
        "LICENSE.txt",
    ]
    if (cases_path.parent / "IaCGen-LICENSE").exists():
        shutil.copyfile(
            cases_path.parent / "IaCGen-LICENSE", dataset / "IaCGen-LICENSE"
        )
        helpers.append("IaCGen-LICENSE")
    shutil.copyfile(Path(__file__).with_name("run.py"), dataset / "run.py")
    old = ROOT / "experiments/kaggle-local-model"
    for source, destination in [
        ("run.py", "local_model.py"),
        ("harness.py", "harness.py"),
        ("prompting.py", "prompting.py"),
    ]:
        shutil.copyfile(old / source, dataset / destination)
    sources = {}
    paths = (
        sorted((ROOT / "iac_agent").rglob("*.py"))
        + sorted((ROOT / "iac_agent/requirements/prompts").glob("*.md"))
        + sorted((ROOT / "iac_agent/requirements/prompts").glob("*.json"))
    )
    with zipfile.ZipFile(dataset / "engine.zip", "x", zipfile.ZIP_DEFLATED) as archive:
        for path in paths:
            if path.is_symlink():
                raise ValueError("Source symlink is not allowed")
            name = path.relative_to(ROOT).as_posix()
            payload = path.read_bytes()
            sources[name] = hashlib.sha256(payload).hexdigest()
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, payload)
    manifest = {
        "model": "Qwen/Qwen2.5-3B-Instruct",
        "revision": "aa8e72537993ba99e69dfaafa59ed015b17504d1",
        "dataset_sha256": dataset_hash(cases_path),
        "source_cases": str(cases_path),
        "method": method,
        "max_seconds": max_seconds,
        "case_ids": [case["id"] for case in cases],
        "repeats": 3,
        "source_hashes": sources,
        "bundle_sha256": dataset_hash(dataset / "engine.zip"),
        "helper_hashes": {name: dataset_hash(dataset / name) for name in helpers},
        "protocol": "Frozen extraction method; one call; 1024 output tokens; greedy; no gold labels on GPU.",
    }
    (dataset / "benchmark-manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n"
    )
    metadata = {
        "id": owner + "/" + slug + "-data",
        "title": "MAGI requirements model screen data",
        "licenses": [{"name": "other"}],
        "description": "Private allowlisted MIT engine sources and frozen model inputs. IaCGen inputs retain Apache-2.0 when present. No credentials or evaluation labels.",
    }
    (dataset / "dataset-metadata.json").write_text(
        json.dumps(metadata, indent=2) + "\n"
    )
    bootstrap = """import hashlib,json,os,subprocess,sys,zipfile
from pathlib import Path
os.environ.update(USE_TF='0',USE_FLAX='0',TOKENIZERS_PARALLELISM='false',HF_HUB_DISABLE_XET='1')
subprocess.check_call([sys.executable,'-m','pip','install','--quiet','--disable-pip-version-check','transformers==4.51.3','accelerate==1.6.0','python-hcl2==8.2.0','jsonschema==4.26.0','opentelemetry-sdk==1.45.3','opentelemetry-exporter-otlp-proto-http==1.45.3'])
found=list(Path('/kaggle/input').rglob('benchmark-manifest.json'))
if len(found)!=1: raise ValueError('Expected one benchmark dataset')
root=found[0].parent
manifest=json.loads(found[0].read_text())
for name,expected in manifest['helper_hashes'].items():
    if hashlib.sha256((root/name).read_bytes()).hexdigest()!=expected: raise ValueError('Helper checksum mismatch: '+name)
bundle=root/'engine.zip'
if bundle.is_file():
    if hashlib.sha256(bundle.read_bytes()).hexdigest()!=manifest['bundle_sha256']: raise ValueError('Bundle checksum mismatch')
    source=Path('/kaggle/working/verified-engine')
    source.mkdir()
    with zipfile.ZipFile(bundle) as archive:
        if set(archive.namelist())!=set(manifest['source_hashes']): raise ValueError('Unexpected source entries')
        for name,expected in manifest['source_hashes'].items():
            target=(source/name).resolve()
            if not target.is_relative_to(source.resolve()): raise ValueError('Unsafe source path')
            payload=archive.read(name)
            if hashlib.sha256(payload).hexdigest()!=expected: raise ValueError('Source checksum mismatch: '+name)
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(payload)
else:
    candidates=list(root.rglob('iac_agent/requirements/runtime.py'))
    if len(candidates)!=1: raise ValueError('Cannot locate expanded source')
    source=candidates[0].parents[2]
    for name,expected in manifest['source_hashes'].items():
        if hashlib.sha256((source/name).read_bytes()).hexdigest()!=expected: raise ValueError('Source checksum mismatch: '+name)
os.environ['PYTHONPATH']=str(source)+os.pathsep+str(root)
subprocess.check_call([sys.executable,str(root/'run.py'),'--input',str(root),'--output','/kaggle/working/results','--max-seconds',str(manifest['max_seconds']),'--method',manifest['method']])
"""
    notebook = {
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
                    "# Frozen conversational baseline: 10 cases × 3 independent calls\nNo API keys or gold labels are uploaded."
                ],
            },
            {
                "cell_type": "code",
                "metadata": {},
                "execution_count": None,
                "outputs": [],
                "source": bootstrap.splitlines(keepends=True),
            },
        ],
    }
    (kernel / "baseline.ipynb").write_text(json.dumps(notebook, indent=2) + "\n")
    (kernel / "kernel-metadata.json").write_text(
        json.dumps(
            {
                "id": owner + "/" + slug,
                "title": slug.replace("-", " "),
                "code_file": "baseline.ipynb",
                "language": "python",
                "kernel_type": "notebook",
                "is_private": True,
                "enable_gpu": True,
                "enable_internet": True,
                "machine_shape": "NvidiaTeslaT4",
                "dataset_sources": [owner + "/" + slug + "-data"],
                "competition_sources": [],
                "kernel_sources": [],
                "model_sources": [],
            },
            indent=2,
        )
        + "\n"
    )
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--owner", required=True)
    parser.add_argument("--slug", default="magi-aws-requirements-baseline-20261218")
    parser.add_argument("--cases", type=Path)
    parser.add_argument(
        "--method", choices=("baseline", "structured", "fewshot"), default="baseline"
    )
    parser.add_argument("--max-seconds", type=int, default=480)
    args = parser.parse_args()
    manifest = build(
        args.output, args.owner, args.slug, args.cases, args.method, args.max_seconds
    )
    print(
        json.dumps(
            {
                "cases": len(manifest["case_ids"]),
                "repeats": manifest["repeats"],
                "output": str(args.output),
            }
        )
    )


if __name__ == "__main__":
    main()
