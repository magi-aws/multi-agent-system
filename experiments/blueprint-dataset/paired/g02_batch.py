"""G02 review-only shards. Preserve exact attachment authority and proof history."""
from collections import Counter
from datetime import datetime,timezone
from pathlib import Path
import copy,json,sys,subprocess,tempfile,zipfile
import jsonpatch
from expansion import (BASE,OUT,WORK,HERE,BANK,PIN,TASKS,bp,inputs,adapter,inspect_cfn,
    check_manifest,checked_delta,encode,lines,read,save,seal_shard,sha,views,write_lines)
from d01_integrate import h,digest,decisions,project_hash
from d01_packet import put,table,seal
from d01_review import load,SEMANTIC
import cfn_adoption as cfn
from native_safe import environment

D02=BASE/'cfn-adoption-20261220-d02'
D02_PIN='a8407a7db4576fb412dddd97ab6b2ceb41177d3c25b3be0f2d778e28c4d88b60'
ADOPT_PIN='c81f5bdb78c088902ecb8609b8cd7d33514cc9d138526b520ed2b1f4a09c8237'
WHEEL=BANK.parent/'cfn_lint-1.64.0-py3-none-any.whl'
PROFILE='magi.cfn-context.g02.2'

def verify_original():
    check_manifest(D02,'content-manifest.json',D02_PIN)
    seeds,_=inputs()
    profile=read(D02/'profile.json')
    assert profile['script_sha256']==h(HERE/'cfn_adoption.py')
    assert profile['official_wheel_sha256']==cfn.WHEEL_SHA==h(WHEEL)
    assert profile['package_files_sha256']==digest(read(D02/'native-tool-package-files.json'))
    assert profile['source_bank_manifest_sha256']==PIN
    summary=read(D02/'summary.json')
    assert summary['candidates']==28 and summary['sources']==summary['native_pass_projects']==14
    rows=lines(D02/'records.jsonl')
    for r in rows:
        k=r['source']
        filename,code=next(iter(seeds[k]['files'].items()))
        assert r['student']['files']==r['files']==seeds[k]['files']
        assert r['views']==views(r)
        assert r['source_sha256']==digest(seeds[k])
        assert r['native_proof_sha256']==h(D02/r['native_proof'])
        assert h(D02/'code'/r['id']/filename)==sha(code.encode())==h(D02/'native-project'/k/filename)
        for key in ['input','blueprint','plan']:
            assert read(D02/key/(r['id']+'.json'))==r[{'input':'student','blueprint':'gold'}.get(key,key)]
        p=read(D02/r['native_proof'])
        verify_log(p,[x for x in rows if x['source']==k],profile)
        r.update(revision=1,alignment=r['source_alignment'],catalog=adapter(r['gold']),profile_sha256=profile['parent_catalogue_sha256'])
    assert rows==load('g02_first','adopt',ADOPT_PIN)
    return rows

def proof_context(rows,profile):
    assert len(rows)==2 and {r['language'] for r in rows}=={'en','vi'}
    assert rows[0]['files']==rows[1]['files'] and rows[0]['plan']==rows[1]['plan']
    assert rows[0]['source_sha256']==rows[1]['source_sha256']
    return dict(profile_sha256=digest(profile),project_sha256=project_hash(rows[0]),source_sha256=rows[0]['source_sha256'],
        rows={r['id']:dict(student_sha256=digest(r['student']),blueprint_sha256=digest(r['gold']),plan_sha256=digest(r['plan'])) for r in rows})

def verify_log(p,rows,profile):
    assert p['context']==proof_context(rows,profile)
    assert p['context_sha256']==digest(p['context'])
    assert p['command']==[*cfn.lint_command(),'--format','json',next(iter(rows[0]['files']))]
    for key in ('stdout','stderr'):assert p[key+'_sha256']==sha(p[key].encode())
    assert p['status']=='PASS' and p['exit']==0 and not json.loads(p['stdout'])

def native(rows,stage,name):
    """New context only. Use verified CFN runner in an isolated directory."""
    dest=WORK/stage/(name+'-proofs')
    dest.mkdir(parents=True,exist_ok=False)
    package=cfn.verify_lint_package(WHEEL)
    assert digest(package)==read(D02/'profile.json')['package_files_sha256']
    profile=dict(version=PROFILE,wheel_sha256=h(WHEEL),package_sha256=digest(package),
                 runner_sha256=h(HERE/'cfn_adoption.py'),environment_sha256=h(HERE/'native_safe.py'),
                 script_sha256=h(Path(__file__)),python_sha256=h(Path(sys.executable)),scope='offline static lint only')
    save(dest/'profile.json',profile)
    for sid in sorted({r['source'] for r in rows if r['files']}):
        pair=[r for r in rows if r['source']==sid and r['files']]
        ctx=proof_context(pair,profile)
        assert len(pair[0]['files'])==1
        fn,code=next(iter(pair[0]['files'].items()))
        assert fn==Path(fn).name and not fn.startswith('-') and fn.endswith(('.yaml','.json','.yml'))
        command=[*cfn.lint_command(),'--format','json',fn]
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp)
            put(d/fn,code)
            started=datetime.now(timezone.utc).isoformat()
            result=subprocess.run(command,cwd=d,env=environment(d),capture_output=True,timeout=120)
            assert h(d/fn)==ctx['project_sha256'][fn]
        proof=dict(command=command,context=ctx,context_sha256=digest(ctx),started=started,
             finished=datetime.now(timezone.utc).isoformat(),exit=result.returncode,
             stdout=result.stdout.decode(),stderr=result.stderr.decode(),stdout_sha256=sha(result.stdout),
             stderr_sha256=sha(result.stderr),status='PASS' if result.returncode==0 else 'FAIL')
        path=dest/(sid+'.json')
        save(path,proof)
        verify_log(proof,pair,profile)
        for row in pair:
            row.update(native_status=proof['status'],native_proof='native/'+path.name,native_proof_sha256=h(path))
    assert cfn.verify_lint_package(WHEEL)==package

def repair_adoption(row,caveat):
    revised=copy.deepcopy(row)
    fn=next(iter(row['files']))
    g=revised['gold']
    answer=dict(template_file=fn,notation='JSON' if fn.endswith('.json') else 'YAML',complete_template=True,
                deployment_inputs='declared_parameters',preserve_parameter_defaults=True)
    g['constraints']['response_contract']=answer
    g['evidence'].extend([dict(path='/constraints/response_contract',source='turn:0',quote=row['student']['conversation'][0]['content']),
                          dict(path='/constraints/response_contract/notation',source='file:'+fn,quote=row['files'][fn])])
    revised['plan'].update(version=PROFILE,original_template_limits=caveat)
    revised['plan']['bindings']['response_contract']=answer
    revised.update(revision=2,views=views(revised),catalog=adapter(g))
    assert revised['student']==row['student'] and revised['files']==row['student']['files']
    return revised

def adopt():
    old=verify_original()
    reviews=decisions('g02_first','adopt',ADOPT_PIN)
    limits=read(WORK/'g02_d02_review/limitations.json')
    assert set(limits)=={r['source'] for r in old}
    rows=[repair_adoption(r,limits[r['source']]) for r in old]
    for row in rows:validate_response(row)
    native(rows,'g02_final','adopt')
    seal_shard('adopt',rows,inputs()[0],'g02_final')

def validate_response(row):
    fn,code=next(iter(row['student']['files'].items()))
    assert row['files']==row['student']['files']
    obs,context=inspect_cfn(code)
    g=row['gold']
    assert g['observed_resources']==obs
    assert g['resources']==[dict(node,operation='create') for node in obs]
    assert all(g['constraints'][k]==v for k,v in context.items())
    response=g['constraints']['response_contract']
    assert response['complete_template'] and response['template_file']==fn
    assert response['notation']==('JSON' if fn.endswith('.json') else 'YAML')
    if response['notation']=='JSON':
        assert json.loads(code)['Resources']
    assert response==row['catalog']['projection']['constraints']['response_contract']
    assert row['plan']['bindings']['native_context']==context
    assert row['plan']['bindings']['parameters']==context['template_context'].get('Parameters',{})
    assert row['plan']['bindings']['logical_ids']==[n['id'] for n in obs]
    assert row['views']==views(row)

if __name__=='__main__':
    assert __debug__
    if sys.argv[1:] == ['verify']:
        print(len(verify_original()))
    elif sys.argv[1:] == ['revise']:
        adopt()
    else:
        raise SystemExit('Expected verify or revise')
