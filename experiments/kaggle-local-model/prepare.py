"""Build a private Kaggle pilot from explicitly allowlisted engine sources."""
import argparse
from collections import Counter
import hashlib
import inspect
import json
from pathlib import Path
import random
import shutil
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SEED = 20261213


def select_cases(cases, seed=SEED):
    """Ten cases per difficulty, retaining all four generation families."""
    rng = random.Random(seed)
    selected = []
    for level in ("easy", "medium", "hard"):
        for task, count in (("generate", 4), ("clarify", 2), ("reject", 3), ("inspect", 1)):
            pool = [case for case in cases if case["level"] == level and case["task"] == task]
            rng.shuffle(pool)
            chosen, categories = [], set()
            for case in pool:
                if case["category"] not in categories:
                    chosen.append(case)
                    categories.add(case["category"])
                    if len(chosen) == count:
                        break
            chosen_ids = {case["id"] for case in chosen}
            chosen.extend(case for case in pool if case["id"] not in chosen_ids)
            if len(chosen) < count:
                raise ValueError(f"Insufficient cases for {level}/{task}")
            selected.extend(chosen[:count])
    return selected


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def materialize_inputs(root, work):
    """Kaggle expands uploaded ZIPs; rebuild the exact bundle after verifying files."""
    if (root / "magi-engine.zip").is_file():
        return root
    manifest = json.loads((root / "selection-manifest.json").read_text())
    sources = [path.parent.parent for path in root.rglob("workflow.py") if path.parent.name == "iac_agent"]
    if len(sources) != 1:
        raise ValueError("Cannot locate the expanded engine source snapshot")
    source = sources[0]
    work.mkdir(parents=True, exist_ok=False)
    names = ("selection-manifest.json", "cases.json", "system-1000.json", "run.py", "LICENSE.txt")
    for name in (*names, *manifest.get("helper_hashes", {})):
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / name, work / name)
    with zipfile.ZipFile(work / "magi-engine.zip", "x", zipfile.ZIP_DEFLATED) as archive:
        for name, expected in sorted(manifest["source_hashes"].items()):
            payload = (source / name).read_bytes()
            if hashlib.sha256(payload).hexdigest() != expected:
                raise ValueError(f"Expanded source checksum mismatch: {name}")
            item = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            item.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(item, payload)
    if hashlib.sha256((work / "magi-engine.zip").read_bytes()).hexdigest() != manifest["bundle_sha256"]:
        raise ValueError("Reconstructed bundle checksum mismatch")
    return work


def build(output, owner, slug, model, *, intake_model=None, selection="pilot", shards=1, trace=False,
          modes=None, max_seconds=None, trace_stream=False, harnesses=None, cases_file=None):
    dataset = output / "dataset"
    kernel = output / "kernel"
    dataset.mkdir(parents=True, exist_ok=False)
    kernel.mkdir()
    corpus = ROOT / "eval/system-1000.json"
    all_cases = json.loads(corpus.read_text(encoding="utf-8"))
    selected = json.loads(cases_file.read_text()) if cases_file else all_cases if selection == "all" else select_cases(all_cases)
    modes = modes or (["full"] if selection == "all" else ["full", "catalog_fast"])
    max_seconds = max_seconds or (7200 if selection == "all" else 1200)
    harnesses = harnesses or ['baseline']
    write_json(dataset / "cases.json", selected)
    shutil.copyfile(corpus, dataset / "system-1000.json")
    shutil.copyfile(HERE / "run.py", dataset / "run.py")
    shutil.copyfile(ROOT / "LICENSE", dataset / "LICENSE.txt")
    helpers = ["launch.py", "trace_io.py", "harness.py", "prompting.py"]
    for name in helpers:
        shutil.copyfile(HERE / name, dataset / name)
    if any(value != 'baseline' for value in harnesses):
        vendor = HERE / 'vendor-lmfe'
        provenance = json.loads((vendor / 'provenance.json').read_text())
        for name, expected in provenance['source_hashes'].items():
            if hashlib.sha256((vendor / name).read_bytes()).hexdigest() != expected:
                raise ValueError(f'Cloned vendor source differs from provenance: {name}')
        for source, name in [('LICENSE', 'LMFE-LICENSE.txt'), ('provenance.json', 'harness-provenance.json')]:
            shutil.copyfile(vendor / source, dataset / name)
            helpers.append(name)
    hashes = {}
    with zipfile.ZipFile(dataset / "magi-engine.zip", "x", zipfile.ZIP_DEFLATED) as archive:
        # Never upload .env, credentials, databases, Git metadata or local run data.
        paths = [(path, ROOT) for path in sorted((ROOT / 'iac_agent').rglob('*.py'))]
        if any(value != 'baseline' for value in harnesses):
            paths += [(path, vendor) for path in sorted((vendor / 'lmformatenforcer').rglob('*.py'))]
        for path, base in paths:
            if path.is_symlink():
                raise ValueError(f"Symlinks cannot enter source bundle: {path.name}")
            name = path.relative_to(base).as_posix()
            payload = path.read_bytes()
            hashes[name] = hashlib.sha256(payload).hexdigest()
            item = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            item.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(item, payload)
    manifest = {"schema": "magi.kaggle-pilot.v1", "seed": SEED, "selection": selection,
        'evaluation_source': str(cases_file) if cases_file else 'eval/system-1000.json',
        'fixture_gate': cases_file is None,
        "source_dataset": "eval/system-1000.json", "source_dataset_sha256": hashlib.sha256(corpus.read_bytes()).hexdigest(),
        "selected_ids": [case["id"] for case in selected],
        "tasks": dict(Counter(case["task"] for case in selected)),
        "levels": dict(Counter(case["level"] for case in selected)),
        "source_hashes": hashes,
        "helper_hashes": {name: hashlib.sha256((dataset / name).read_bytes()).hexdigest()
                          for name in helpers},
        "harnesses": harnesses,
        "harness_provenance": (json.loads((HERE / 'vendor-lmfe/provenance.json').read_text())
                               if any(value != 'baseline' for value in harnesses) else None),
        "bundle_sha256": hashlib.sha256((dataset / "magi-engine.zip").read_bytes()).hexdigest(),
        "cases_sha256": hashlib.sha256((dataset / "cases.json").read_bytes()).hexdigest(),
        "runner_sha256": hashlib.sha256((dataset / "run.py").read_bytes()).hexdigest()}
    write_json(dataset / "selection-manifest.json", manifest)
    write_json(dataset / "dataset-metadata.json", {"id": f"{owner}/{slug}-data",
        "title": (slug.replace("-", " ") + " data")[:50],
        "licenses": [{"name": "other"}],
        "description": "Private MAGI-AWS synthetic regression dataset and engine source snapshot. "
            "Engine and original cases retain their MIT license; see LICENSE.txt. "
            f"{len(selected)} internal synthetic evaluation cases. "
            "This is not an independent external benchmark or deployment test."})
    dependencies = (HERE / "requirements.txt").read_text().splitlines()
    dependencies = [line for line in dependencies if line and not line.startswith("#")]
    if any(value != 'baseline' for value in harnesses):
        dependencies += ['interegular==0.3.3', 'pydantic==2.12.5', 'packaging==25.0', 'PyYAML==6.0.3']
    bootstrap = ("import os, subprocess, sys\n"
        "os.environ.update(USE_TF='0', USE_FLAX='0', TOKENIZERS_PARALLELISM='false', HF_HUB_DISABLE_XET='1')\n"
        f"subprocess.check_call([sys.executable, '-m', 'pip', 'install', '--quiet', '--disable-pip-version-check', *{dependencies!r}])\n")
    arguments = ["--input", "INPUT_DIRECTORY", "--output", "/kaggle/working/results", "--model", model,
        "--shards", str(shards), "--max-seconds", str(max_seconds), "--experiment-id", slug, "--modes", *modes]
    if intake_model:
        arguments += ["--intake-model", intake_model]
    arguments += ['--harnesses', *harnesses]
    if trace:
        arguments.append("--trace-recording")
    if trace_stream:
        arguments.append("--trace-stream")
    if model == "Qwen/Qwen2.5-3B-Instruct":
        arguments += ["--revision", "aa8e72537993ba99e69dfaafa59ed015b17504d1"]
    if intake_model == "Qwen/Qwen2.5-0.5B-Instruct":
        arguments += ["--intake-revision", "main"]
    execute = ("from pathlib import Path\nimport runpy, json, shutil, zipfile, hashlib\n"
        + inspect.getsource(materialize_inputs) + "\n"
        "data = next(Path('/kaggle/input').rglob('selection-manifest.json')).parent\n"
        "data = materialize_inputs(data, Path('/kaggle/working/pilot-input'))\n"
        f"arguments = {arguments!r}\n"
        "arguments[1] = str(data)\n"
        "sys.argv = [str(data / 'launch.py'), *arguments]\n"
        "runpy.run_path(str(data / 'launch.py'), run_name='__main__')\n")
    def cell(kind, content):
        value = {"cell_type": kind, "id": hashlib.sha256(content.encode()).hexdigest()[:12],
                 "metadata": {}, "source": content.splitlines(keepends=True)}
        if kind == "code":
            value.update(execution_count=None, outputs=[])
        return value
    write_json(kernel / "pilot.ipynb", {"nbformat": 4, "nbformat_minor": 5,
        "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}},
        "cells": [cell("markdown", f"# MAGI-AWS local model evaluation\n{len(selected)} internal synthetic cases; modes: {', '.join(modes)}. "
            f"Generation model: {model}; intake model: {intake_model or model}. "
            "Model inference runs on the Kaggle GPU. No paid LLM APIs, AWS calls or Terraform apply. "
            "Inspection cases do not call the model. Expected labels remain in the evaluator. "
            f"Harness variants: {', '.join(harnesses)}. "
            + ("Traces stream to the host over Kaggle logs for live LangSmith upload. " if trace_stream else
               "OTLP traces are recorded as files for upload after completion. ")
            + "Credentials stay on the host.\n"),
            cell("code", bootstrap), cell("code", execute)]})
    write_json(kernel / "kernel-metadata.json", {"id": f"{owner}/{slug}",
        "title": slug.replace("-", " "), "code_file": "pilot.ipynb",
        "language": "python", "kernel_type": "notebook", "is_private": True,
        "enable_gpu": True, "enable_internet": True, "machine_shape": "NvidiaTeslaT4",
        "dataset_sources": [f"{owner}/{slug}-data"], "competition_sources": [],
        "kernel_sources": [], "model_sources": []})
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New build directory")
    parser.add_argument("--owner", required=True)
    parser.add_argument("--slug", default="magi-aws-local-model-pilot-20261213")
    parser.add_argument("--model", default="Qwen/Qwen2.5-3B-Instruct")
    parser.add_argument("--intake-model", help="Optional smaller model used only for requirements and clarification.")
    parser.add_argument("--selection", choices=("pilot", "all"), default="pilot")
    parser.add_argument("--shards", type=int, choices=(1, 2), default=1)
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--trace-stream", action="store_true")
    parser.add_argument("--modes", nargs="+", choices=("full", "catalog_fast"))
    parser.add_argument("--max-seconds", type=int)
    from harness import VARIANTS
    parser.add_argument("--harnesses", nargs='+', choices=VARIANTS)
    parser.add_argument('--cases-file', type=Path)
    args = parser.parse_args()
    result = build(args.output, args.owner, args.slug, args.model, intake_model=args.intake_model,
                   selection=args.selection,
                   shards=args.shards, trace=args.trace, modes=args.modes, max_seconds=args.max_seconds,
                   trace_stream=args.trace_stream, harnesses=args.harnesses, cases_file=args.cases_file)
    print(json.dumps({"case_count": len(result["selected_ids"]), **{key: value for key, value in result.items()
                     if key not in {"source_hashes", "selected_ids"}}}, indent=2))


if __name__ == "__main__":
    main()
