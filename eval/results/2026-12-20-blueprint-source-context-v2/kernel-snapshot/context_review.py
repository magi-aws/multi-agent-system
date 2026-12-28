import hashlib,json,subprocess,sys,zipfile
from pathlib import Path
subprocess.check_call([sys.executable,'-m','pip','install','--quiet','--disable-pip-version-check','python-hcl2==8.2.0','PyYAML==6.0.4','jsonschema==4.26.0'])
found=list(Path('/kaggle/input').rglob('context-review-input.json'))
if len(found)!=1: raise ValueError('Expected exactly one source-context input')
manifest_path=found[0]
if hashlib.sha256(manifest_path.read_bytes()).hexdigest()!='af563a61e4706cb5c99076f912847071b551cf1ff8a240a2e5261280c38a0778': raise ValueError('Wrong audit input version')
root=manifest_path.parent
manifest=json.loads(manifest_path.read_text())
for name,expected in manifest['files'].items():
    if name=='construction-snapshot.zip' and not (root/name).exists(): continue
    if hashlib.sha256((root/name).read_bytes()).hexdigest()!=expected: raise ValueError('Input hash mismatch: '+name)
construction=json.loads((root/'construction-input-manifest.json').read_text())
snapshot=Path('/kaggle/temp/construction-snapshot')
snapshot.mkdir(parents=True,exist_ok=False)
if (root/'construction-snapshot.zip').is_file():
    with zipfile.ZipFile(root/'construction-snapshot.zip') as archive:
        if set(archive.namelist())!=set(construction['source_hashes']): raise ValueError('Unexpected construction entries')
        for name,expected in construction['source_hashes'].items():
            target=(snapshot/name).resolve()
            if not target.is_relative_to(snapshot.resolve()): raise ValueError('Unsafe snapshot path')
            data=archive.read(name)
            if hashlib.sha256(data).hexdigest()!=expected: raise ValueError('Construction hash mismatch')
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(data)
else:
    candidates=list(root.rglob('blueprint_data.py'))
    if len(candidates)!=1: raise ValueError('Expected one expanded construction snapshot')
    source=candidates[0].parent
    for name,expected in construction['source_hashes'].items():
        target=(snapshot/name).resolve()
        if not target.is_relative_to(snapshot.resolve()): raise ValueError('Unsafe expanded snapshot path')
        data=(source/name).read_bytes()
        if hashlib.sha256(data).hexdigest()!=expected: raise ValueError('Expanded construction hash mismatch')
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(data)
sys.path.insert(0,str(root))
from recheck import load_snapshot,generation_context_issues
contract=load_snapshot(snapshot,root/'construction-input-manifest.json',manifest['construction_manifest_sha256'])
rows=[json.loads(line) for line in (root/'cohort-seeds.jsonl').read_text().splitlines() if line]
results=[]
for seed in rows:
    issues=generation_context_issues(seed,contract.data)
    results.append({'seed_id':seed['id'],'source_format':seed['source_format'],'family':seed['family'],'context_issues':issues,'generation_reference_status':'WITHHELD_UNREPRESENTED_SOURCE_CONTEXT' if issues else 'PENDING_NATIVE_AND_SEMANTIC_REVIEW','training_ready':False})
output=Path('/kaggle/working/source-context-audit')
output.mkdir()
(output/'source-context-cases.jsonl').write_text(''.join(json.dumps(row,ensure_ascii=False)+'\n' for row in results))
summary={'schema':'magi.source-context-audit.v1','source_fixtures_checked':len(rows),'fixtures_with_context_gaps':sum(bool(row['context_issues']) for row in results),'model_calls':0,'labels_generated':0,'final_dataset_review_complete':False,'training_ready':False,'benchmark_started':False,'input_manifest_sha256':'af563a61e4706cb5c99076f912847071b551cf1ff8a240a2e5261280c38a0778','construction_manifest_sha256':manifest['construction_manifest_sha256']}
(output/'source-context-audit.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
(output/'input-manifest.json').write_bytes(manifest_path.read_bytes())
print(json.dumps(summary),flush=True)
