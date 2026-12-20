"""Prepare a private CPU Kaggle job that materializes the readable preview."""

import argparse
import hashlib
import json
import shutil
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--construction-input", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--owner", default="phanmnhtn")
    parser.add_argument("--review-decisions", type=Path)
    args = parser.parse_args()
    dataset, kernel = args.output / "dataset", args.output / "kernel"
    dataset.mkdir(parents=True, exist_ok=False)
    kernel.mkdir()
    construction = json.loads(
        (args.construction_input / "label-input-manifest.json").read_text()
    )
    payloads = {}
    with zipfile.ZipFile(
        args.construction_input / "blueprint-label-code.zip"
    ) as source:
        for name, expected in construction["source_hashes"].items():
            payload = source.read(name)
            if hashlib.sha256(payload).hexdigest() != expected:
                raise ValueError("Construction source hash mismatch")
            payloads[name] = payload
    for name in ("preview_cases.py", "readable.py", "materialize_preview.py"):
        payloads[name] = (HERE / name).read_bytes()
    if args.review_decisions:
        payloads["finalize_preview.py"] = (HERE / "finalize_preview.py").read_bytes()
        shutil.copyfile(args.review_decisions, dataset / "review-decisions.json")
    with zipfile.ZipFile(
        dataset / "preview-code.zip", "x", zipfile.ZIP_DEFLATED
    ) as archive:
        for name, payload in payloads.items():
            archive.writestr(name, payload)
    for name in ("cohort-seeds.jsonl", "native-preflight-cases.jsonl"):
        shutil.copyfile(args.evidence / name, dataset / name)
    for name in ("LICENSE.txt", "NOTICE.txt", "TOOLS-LICENSE.txt"):
        shutil.copyfile(args.construction_input / name, dataset / name)
    manifest = {
        "schema": "magi.readable-preview-input.v1",
        "source_hashes": {
            name: hashlib.sha256(payload).hexdigest()
            for name, payload in payloads.items()
        },
        "cohort_sha256": hashlib.sha256(
            (dataset / "cohort-seeds.jsonl").read_bytes()
        ).hexdigest(),
        "native_cases_sha256": hashlib.sha256(
            (dataset / "native-preflight-cases.jsonl").read_bytes()
        ).hexdigest(),
        "label_origin": "agent_authored_curated_preview",
        "planned_records": 8,
        "model_inference": False,
        "training_started": False,
    }
    if args.review_decisions:
        manifest["review_decisions_sha256"] = hashlib.sha256(
            (dataset / "review-decisions.json").read_bytes()
        ).hexdigest()
    write_json(dataset / "preview-input-manifest.json", manifest)
    expected = hashlib.sha256(
        (dataset / "preview-input-manifest.json").read_bytes()
    ).hexdigest()
    dataset_id = args.owner + "/magi-aws-blueprint-preview-tools-20261220"
    write_json(
        dataset / "dataset-metadata.json",
        {
            "id": dataset_id,
            "title": "MAGI AWS blueprint preview tools 20261220",
            "licenses": [{"name": "other"}],
            "description": "Private preview materialization tools, pinned construction snapshot, source cohort and actual native-check evidence. Original per-source license/provenance retained. MIT tools and authored examples; Apache LICENSE/NOTICE included. No secrets, weights or model calls.",
        },
    )
    code = """import hashlib,json,os,subprocess,sys,zipfile
from pathlib import Path
subprocess.check_call([sys.executable,'-m','pip','install','--quiet','--disable-pip-version-check','python-hcl2==8.2.0','PyYAML==6.0.4','jsonschema==4.26.0'])
found=list(Path('/kaggle/input').rglob('preview-input-manifest.json'))
if len(found)!=1: raise ValueError('Expected one preview input')
root=found[0].parent
if hashlib.sha256(found[0].read_bytes()).hexdigest()!='__MANIFEST_SHA256__': raise ValueError('Wrong preview input version')
manifest=json.loads(found[0].read_text())
if manifest.get('review_decisions_sha256') and hashlib.sha256((root/'review-decisions.json').read_bytes()).hexdigest()!=manifest['review_decisions_sha256']: raise ValueError('Review decision hash mismatch')
for name,key in [('cohort-seeds.jsonl','cohort_sha256'),('native-preflight-cases.jsonl','native_cases_sha256')]:
    if hashlib.sha256((root/name).read_bytes()).hexdigest()!=manifest[key]: raise ValueError('Evidence hash mismatch')
destination=Path('/kaggle/temp/preview-code')
destination.mkdir(parents=True,exist_ok=False)
if (root/'preview-code.zip').is_file():
    with zipfile.ZipFile(root/'preview-code.zip') as archive:
        if set(archive.namelist())!=set(manifest['source_hashes']): raise ValueError('Unexpected source entries')
        for name,expected in manifest['source_hashes'].items():
            target=(destination/name).resolve()
            if not target.is_relative_to(destination.resolve()): raise ValueError('Unsafe source path')
            data=archive.read(name)
            if hashlib.sha256(data).hexdigest()!=expected: raise ValueError('Source hash mismatch')
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(data)
else:
    candidates=list(root.rglob('materialize_preview.py'))
    if len(candidates)!=1: raise ValueError('Expected one expanded preview source')
    source=candidates[0].parent
    for name,expected in manifest['source_hashes'].items():
        target=(destination/name).resolve()
        if not target.is_relative_to(destination.resolve()): raise ValueError('Unsafe expanded source path')
        data=(source/name).read_bytes()
        if hashlib.sha256(data).hexdigest()!=expected: raise ValueError('Expanded source hash mismatch')
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(data)
os.environ['PYTHONPATH']=str(destination)
output=Path('/kaggle/working/blueprint-preview')
try:
    subprocess.check_call([sys.executable,str(destination/'materialize_preview.py'),'--seeds',str(root/'cohort-seeds.jsonl'),'--native-cases',str(root/'native-preflight-cases.jsonl'),'--output',str(output)])
    (output/'metadata/creation-input-manifest.json').write_bytes(found[0].read_bytes())
    if manifest.get('review_decisions_sha256'):
        subprocess.check_call([sys.executable,str(destination/'finalize_preview.py'),'--dataset',str(output),'--decisions',str(root/'review-decisions.json')])
finally:
    with zipfile.ZipFile('/kaggle/working/preview-build.zip','x',zipfile.ZIP_DEFLATED) as archive:
        if output.exists():
            for path in sorted(output.rglob('*')):
                if path.is_file(): archive.write(path,Path('blueprint-preview')/path.relative_to(output))
""".replace("__MANIFEST_SHA256__", expected)
    compile(code, "build_preview.py", "exec")
    (kernel / "build_preview.py").write_text(code)
    write_json(
        kernel / "kernel-metadata.json",
        {
            "id": args.owner + "/magi-aws-blueprint-readable-preview-20261220",
            "title": "MAGI AWS blueprint readable preview 20261220",
            "code_file": "build_preview.py",
            "language": "python",
            "kernel_type": "script",
            "is_private": True,
            "enable_gpu": False,
            "enable_internet": True,
            "dataset_sources": [dataset_id],
            "kernel_sources": [],
            "competition_sources": [],
            "model_sources": [],
        },
    )
    print(
        json.dumps(
            {
                "dataset": dataset_id,
                "source_files": len(payloads),
                "preview_rows": 8,
                "manifest_sha256": expected,
            }
        )
    )


if __name__ == "__main__":
    main()
