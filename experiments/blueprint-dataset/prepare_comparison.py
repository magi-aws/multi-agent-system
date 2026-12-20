"""Prepare one private Kaggle notebook for the requested multi-model preview."""

import argparse
import hashlib
import json
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preview", type=Path, required=True)
    parser.add_argument("--construction-input", type=Path, required=True)
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--owner", default="phanmnhtn")
    args = parser.parse_args()
    card = json.loads((args.preview / "metadata/dataset-card.json").read_text())
    if (
        not card["preview_double_check_complete"]
        or card["formal_model_selection_allowed"]
    ):
        raise ValueError("A double-checked preview is required")
    dataset, kernel = args.output / "dataset", args.output / "kernel"
    dataset.mkdir(parents=True, exist_ok=False)
    kernel.mkdir()
    construction = json.loads(
        (args.construction_input / "label-input-manifest.json").read_text()
    )
    with zipfile.ZipFile(
        args.construction_input / "blueprint-label-code.zip"
    ) as source:
        payload = source.read("blueprint_data.py")
    if (
        hashlib.sha256(payload).hexdigest()
        != construction["source_hashes"]["blueprint_data.py"]
    ):
        raise ValueError("Contract snapshot hash mismatch")
    payloads = {
        "blueprint_data.py": payload,
        **{
            name: (HERE / name).read_bytes()
            for name in (
                "preview_metrics.py",
                "preview_compare.py",
                "preview_code.py",
                "generation_prompts.py",
                "compare_tasks.py",
                "native_validate.py",
            )
        },
    }
    with zipfile.ZipFile(
        dataset / "comparison-code.zip", "x", zipfile.ZIP_DEFLATED
    ) as archive:
        for name, data in payloads.items():
            archive.writestr(name, data)
    (dataset / "model-pins.json").write_bytes(args.models.read_bytes())
    manifest = {
        "schema": "magi.preview-comparison-input.v1",
        "source_hashes": {
            name: hashlib.sha256(data).hexdigest() for name, data in payloads.items()
        },
        "model_pins_sha256": hashlib.sha256(args.models.read_bytes()).hexdigest(),
        "preview_records_sha256": hashlib.sha256(
            (args.preview / "metadata/records.json").read_bytes()
        ).hexdigest(),
        "preview_review_sha256": hashlib.sha256(
            (args.preview / "metadata/preview-double-check.json").read_bytes()
        ).hexdigest(),
        "purpose": "requested_development_preview_only",
        "models": 3,
        "variants": 2,
        "scored_cases_per_variant": 6,
        "tasks": [
            "requirements_to_blueprint",
            "requirements_to_code",
            "blueprint_to_code",
            "pipeline_to_code",
        ],
        "maximum_scored_rows": 144,
        "maximum_runtime_seconds": 7200,
        "formal_model_selection_allowed": False,
        "training_started": False,
    }
    save(dataset / "comparison-input-manifest.json", manifest)
    expected = hashlib.sha256(
        (dataset / "comparison-input-manifest.json").read_bytes()
    ).hexdigest()
    tools_id = args.owner + "/magi-aws-blueprint-comparison-tools-20261220"
    save(
        dataset / "dataset-metadata.json",
        {
            "id": tools_id,
            "title": "MAGI AWS blueprint comparison tools 20261220",
            "licenses": [{"name": "other"}],
            "description": "Private model-preview runner, pinned contract and public model revisions. No weights, secrets or training jobs. Dataset labels are kept in the separate readable preview dataset.",
        },
    )
    code = """import hashlib,json,os,subprocess,sys,zipfile
from pathlib import Path
os.environ['HF_HOME']='/kaggle/temp/magi-preview-hf'
os.environ['TOKENIZERS_PARALLELISM']='false'
os.environ['HF_HUB_DISABLE_PROGRESS_BARS']='1'
subprocess.check_call([sys.executable,'-m','pip','install','--quiet','--disable-pip-version-check','transformers==4.57.6','accelerate==1.12.0','bitsandbytes==0.49.2','huggingface_hub==0.36.0','python-hcl2==8.2.0','PyYAML==6.0.4','jsonschema==4.26.0','cfn-lint==1.64.0'])
# These text-only models do not require the image/audio libraries in the image.
subprocess.check_call([sys.executable,'-m','pip','uninstall','--yes','--quiet','torchvision','torchaudio','librosa'])
found=list(Path('/kaggle/input').rglob('comparison-input-manifest.json'))
if len(found)!=1: raise ValueError('Expected one comparison input')
root=found[0].parent
if hashlib.sha256(found[0].read_bytes()).hexdigest()!='__INPUT_SHA256__': raise ValueError('Wrong comparison input version')
manifest=json.loads(found[0].read_text())
if hashlib.sha256((root/'model-pins.json').read_bytes()).hexdigest()!=manifest['model_pins_sha256']: raise ValueError('Model pin hash mismatch')
destination=Path('/kaggle/temp/comparison-code')
destination.mkdir(parents=True,exist_ok=False)
if (root/'comparison-code.zip').is_file():
    with zipfile.ZipFile(root/'comparison-code.zip') as archive:
        if set(archive.namelist())!=set(manifest['source_hashes']): raise ValueError('Unexpected source entries')
        for name,expected in manifest['source_hashes'].items():
            target=(destination/name).resolve()
            if not target.is_relative_to(destination.resolve()): raise ValueError('Unsafe source path')
            data=archive.read(name)
            if hashlib.sha256(data).hexdigest()!=expected: raise ValueError('Source hash mismatch')
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(data)
else:
    candidates=list(root.rglob('preview_compare.py'))
    if len(candidates)!=1: raise ValueError('Expected one expanded comparison source')
    source=candidates[0].parent
    for name,expected in manifest['source_hashes'].items():
        data=(source/name).read_bytes()
        if hashlib.sha256(data).hexdigest()!=expected: raise ValueError('Expanded source hash mismatch')
        (destination/name).write_bytes(data)
cards=list(Path('/kaggle/input').rglob('dataset-card.json'))
if len(cards)!=1:
    archives=list(Path('/kaggle/input').rglob('dataset.zip'))
    if len(archives)!=1: raise ValueError('Expected one readable preview dataset')
    data_root=Path('/kaggle/temp/readable-dataset')
    data_root.mkdir(parents=True,exist_ok=False)
    with zipfile.ZipFile(archives[0]) as archive:
        for name in archive.namelist():
            target=(data_root/name).resolve()
            if not target.is_relative_to(data_root.resolve()): raise ValueError('Unsafe data path')
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(archive.read(name))
    cards=list(data_root.rglob('dataset-card.json'))
if len(cards)!=1: raise ValueError('Ambiguous preview metadata')
preview=cards[0].parent.parent
for name,key in [('metadata/records.json','preview_records_sha256'),('metadata/preview-double-check.json','preview_review_sha256')]:
    if hashlib.sha256((preview/name).read_bytes()).hexdigest()!=manifest[key]: raise ValueError('Preview review/data hash mismatch')
for name,expected in json.loads((preview/'metadata/content-manifest.json').read_text()).items():
    target=(preview/name).resolve()
    if not target.is_relative_to(preview.resolve()) or hashlib.sha256(target.read_bytes()).hexdigest()!=expected: raise ValueError('Preview content hash mismatch')
os.environ['PYTHONPATH']=str(destination)
sys.path.insert(0,str(destination))
from native_validate import install_terraform
terraform=install_terraform(Path('/kaggle/temp/native-tools'))
subprocess.check_call([sys.executable,str(destination/'compare_tasks.py'),'--dataset',str(preview),'--models',str(root/'model-pins.json'),'--output','/kaggle/working/evaluation','--terraform',str(terraform)])
""".replace("__INPUT_SHA256__", expected)
    compile(code, "compare-models.ipynb", "exec")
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
                "id": "overview",
                "metadata": {},
                "source": [
                    "# MAGI — so sánh nhiều model, đủ ba hướng trong một lần chạy\n\nDataset preview có 8 mẫu đã double-check. Hai mẫu 0001/0002 làm few-shot; cùng 6 mẫu còn lại dùng cho cả hai cấu hình prompt và cả 3 model.\n\nĐo yêu cầu → blueprint, yêu cầu → code trực tiếp, blueprint chuẩn → code; chạy thêm yêu cầu → blueprint model sinh → code để đo lỗi lan truyền. Code được kiểm tra native và độ khớp thuộc tính VPC/S3; chưa deploy AWS.\n\nChạy Save Version → Save & Run All một lần. GPU 0 chạy 3B rồi 4B, GPU 1 chạy 8B 4-bit nếu Kaggle cấp hai GPU.\n\nXem summary.csv theo từng hướng, aggregate.csv tổng hợp ba hướng chính, per-case.csv, comparison.html và raw outputs trong evaluation.zip. Đây là development preview, chưa chọn model fine-tune và không train trong notebook này.\n"
                ],
            },
            {
                "cell_type": "code",
                "id": "run-comparison",
                "metadata": {},
                "execution_count": None,
                "outputs": [],
                "source": code.splitlines(keepends=True),
            },
        ],
    }
    save(kernel / "compare-models.ipynb", notebook)
    save(
        kernel / "kernel-metadata.json",
        {
            "id": args.owner + "/magi-aws-blueprint-model-preview-20261220",
            "title": "MAGI AWS blueprint model preview 20261220",
            "code_file": "compare-models.ipynb",
            "language": "python",
            "kernel_type": "notebook",
            "is_private": True,
            "enable_gpu": True,
            "enable_internet": True,
            "machine_shape": "NvidiaTeslaT4",
            "dataset_sources": [
                args.owner + "/magi-aws-blueprint-preview-20261220",
                tools_id,
            ],
            "kernel_sources": [],
            "competition_sources": [],
            "model_sources": [],
        },
    )
    print(
        json.dumps(
            {
                "tools_dataset": tools_id,
                "notebook": args.owner + "/magi-aws-blueprint-model-preview-20261220",
                "preview_only": True,
                "models": 3,
                "variants": 2,
                "maximum_scored_rows": 144,
                "maximum_runtime_seconds": 7200,
            }
        )
    )


if __name__ == "__main__":
    main()
