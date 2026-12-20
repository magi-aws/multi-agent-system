"""Freeze a CPU-only Kaggle recheck of one completed comparison, without inference."""

import argparse
import hashlib
import json
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def build(original, tools, preview, output):
    report = json.loads((original / "preview-report.json").read_text())
    if not report["complete"] or report["selection_allowed"]:
        raise ValueError("Expected a completed development comparison")
    with zipfile.ZipFile(original / "evaluation.zip") as archive:
        old = {
            name.removeprefix("evaluation/"): archive.read(name)
            for name in archive.namelist()
            if not name.endswith("/")
        }
    batches = [
        json.loads(data)
        for name, data in old.items()
        if name.endswith("/outcomes.json")
    ]
    if len(batches) != 3 or any(len(batch) != 48 for batch in batches):
        raise ValueError("Expected all 144 original outcomes")
    with zipfile.ZipFile(tools / "comparison-code.zip") as archive:
        contract = archive.read("blueprint_data.py")
    original_manifest = tools / "comparison-input-manifest.json"
    original_inputs = json.loads(original_manifest.read_text())
    if (
        hashlib.sha256(contract).hexdigest()
        != original_inputs["source_hashes"]["blueprint_data.py"]
    ):
        raise ValueError("Original contract checksum mismatch")
    code = {
        "blueprint_data.py": contract,
        **{
            name: (HERE / name).read_bytes()
            for name in (
                "preview_metrics.py",
                "preview_compare.py",
                "preview_code.py",
                "generation_prompts.py",
                "compare_tasks.py",
                "native_validate.py",
                "reassess_comparison.py",
            )
        },
    }
    card = json.loads((preview / "metadata/dataset-card.json").read_text())
    if (
        not card["preview_double_check_complete"]
        or card["formal_model_selection_allowed"]
    ):
        raise ValueError("Expected the reviewed development preview")
    for name, expected in json.loads(
        (preview / "metadata/content-manifest.json").read_text()
    ).items():
        if hashlib.sha256((preview / name).read_bytes()).hexdigest() != expected:
            raise ValueError("Changed reviewed preview content")
    data = {
        str(path.relative_to(preview)): path.read_bytes()
        for path in preview.rglob("*")
        if path.is_file()
    }
    dataset, kernel = output / "dataset", output / "kernel"
    dataset.mkdir(parents=True, exist_ok=False)
    kernel.mkdir()
    manifest = {
        "purpose": "saved_output_cpu_reassessment",
        "additional_model_calls": 0,
        "selection_allowed": False,
        "original_kernel": "phanmnhtn/magi-aws-blueprint-model-preview-20261220/1",
        "original_evaluation_zip_sha256": hashlib.sha256(
            (original / "evaluation.zip").read_bytes()
        ).hexdigest(),
        "original_tools_manifest_sha256": hashlib.sha256(
            original_manifest.read_bytes()
        ).hexdigest(),
        "archives": {},
    }
    for label, payloads, anchor in (
        ("code", code, "reassess_comparison.py"),
        ("original", old, "environment.json"),
        ("preview", data, "metadata/dataset-card.json"),
    ):
        with zipfile.ZipFile(
            dataset / (label + ".zip"), "x", zipfile.ZIP_DEFLATED
        ) as archive:
            for name, payload in payloads.items():
                archive.writestr(name, payload)
        manifest["archives"][label] = {
            "anchor": anchor,
            "files": {
                name: hashlib.sha256(payload).hexdigest()
                for name, payload in payloads.items()
            },
        }
    save(dataset / "reassessment-input-manifest.json", manifest)
    expected = hashlib.sha256(
        (dataset / "reassessment-input-manifest.json").read_bytes()
    ).hexdigest()
    tools_id = "phanmnhtn/magi-aws-comparison-review-input-20261220"
    save(
        dataset / "dataset-metadata.json",
        {
            "id": tools_id,
            "title": "MAGI AWS comparison review input 20261220",
            "licenses": [{"name": "other"}],
            "description": "Private frozen outputs and reviewed preview for CPU-only diagnostics and native revalidation. Original raw responses preserved. No credentials, weights, model calls or training.",
        },
    )
    bootstrap = """import hashlib,json,os,subprocess,sys,zipfile
from pathlib import Path
subprocess.check_call([sys.executable,'-m','pip','install','--quiet','--disable-pip-version-check','python-hcl2==8.2.0','PyYAML==6.0.4','jsonschema==4.26.0','cfn-lint==1.64.0'])
found=list(Path('/kaggle/input').rglob('reassessment-input-manifest.json'))
if len(found)!=1:raise ValueError('Expected one reassessment input')
root=found[0].parent
if hashlib.sha256(found[0].read_bytes()).hexdigest()!='EXPECTED':raise ValueError('Wrong frozen input')
manifest=json.loads(found[0].read_text())
directories={}
for label,details in manifest['archives'].items():
 destination=Path('/kaggle/temp/reassessment')/label
 destination.mkdir(parents=True,exist_ok=False)
 archive=root/(label+'.zip')
 if archive.is_file():
  with zipfile.ZipFile(archive) as bundle:
   if set(bundle.namelist())!=set(details['files']):raise ValueError('Unexpected archive entries')
   payloads={name:bundle.read(name) for name in details['files']}
 else:
  candidates=list(root.rglob(Path(details['anchor']).name))
  if len(candidates)!=1:raise ValueError('Ambiguous expanded input')
  source=candidates[0]
  for _ in Path(details['anchor']).parts:source=source.parent
  payloads={name:(source/name).read_bytes() for name in details['files']}
 for name,expected in details['files'].items():
  target=(destination/name).resolve()
  if not target.is_relative_to(destination.resolve()) or hashlib.sha256(payloads[name]).hexdigest()!=expected:raise ValueError('Content mismatch or unsafe path')
  target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(payloads[name])
 directories[label]=destination
os.environ['PYTHONPATH']=str(directories['code'])
sys.path.insert(0,str(directories['code']))
from native_validate import install_terraform
terraform=install_terraform(Path('/kaggle/temp/reassessment-native-tools'))
subprocess.check_call([sys.executable,str(directories['code']/'reassess_comparison.py'),'--original',str(directories['original']),'--dataset',str(directories['preview']),'--output','/kaggle/working/rechecked/evaluation','--terraform',str(terraform)])
output=Path('/kaggle/working/rechecked')
(output/'reassessment-input-manifest.json').write_bytes(found[0].read_bytes())
with zipfile.ZipFile('/kaggle/working/review-output.zip','x',zipfile.ZIP_DEFLATED) as bundle:
 for path in sorted(output.rglob('*')):
  if path.is_file():bundle.write(path,path.relative_to(output))
""".replace("EXPECTED", expected)
    compile(bootstrap, "review-comparison.ipynb", "exec")
    save(
        kernel / "review-comparison.ipynb",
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
                    "id": "overview",
                    "metadata": {},
                    "source": [
                        "# Kiểm tra lại kết quả benchmark — CPU, không gọi model\nGiữ raw output gốc, tách blueprint không hợp lệ với lỗi thực thi; chạy lại native checks và phát hiện thay đổi ngoài yêu cầu. Bỏ một JSON fence đầy đủ chỉ là diagnostic, không thay điểm strict hay chạy bù pipeline. Chưa chọn model/train LoRA."
                    ],
                },
                {
                    "cell_type": "code",
                    "id": "recheck",
                    "metadata": {},
                    "execution_count": None,
                    "outputs": [],
                    "source": bootstrap.splitlines(keepends=True),
                },
            ],
        },
    )
    save(
        kernel / "kernel-metadata.json",
        {
            "id": "phanmnhtn/magi-aws-comparison-review-20261220",
            "title": "MAGI AWS comparison review 20261220",
            "code_file": "review-comparison.ipynb",
            "language": "python",
            "kernel_type": "notebook",
            "is_private": True,
            "enable_gpu": False,
            "enable_internet": True,
            "dataset_sources": [tools_id],
            "kernel_sources": [],
            "competition_sources": [],
            "model_sources": [],
        },
    )
    return {
        "bundle": str(output),
        "additional_model_calls": 0,
        "input_sha256": expected,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original-output", type=Path, required=True)
    parser.add_argument("--original-tools", type=Path, required=True)
    parser.add_argument("--preview", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            build(args.original_output, args.original_tools, args.preview, args.output)
        )
    )


if __name__ == "__main__":
    main()
