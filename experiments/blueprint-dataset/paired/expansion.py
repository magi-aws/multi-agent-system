"""D01 additive inspection profile. Never overwrite the B01 schema or verdicts."""
import hashlib
import json
import sys
from pathlib import Path
import jsonpatch

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))
import blueprint_data as bp
from rights_d01 import BANK, PIN, sha

BASE=Path('/home/ubuntu/magi-dataset-artifacts')
OUT=BASE/'expand-20261220-d01'
WORK=OUT/'work'
F01=BASE/'review-20261220-b01/final-review-f01/paired-final-f01'
REV=BASE/'review-20261220-b01/revised-payload'
F_PIN='62c71caf6c17a20d55eb24b9a4fbe2a7b47963a6205ebbaefe39c8422c686571'
R_PIN='e7741054bee5baf3e6e6483405a78f966692fdba15452555984879557c7899c4'
TASKS=['requirements_to_blueprint','requirements_to_code','blueprint_to_code']
PROFILE='magi.paired.properties.d01.1'
CATALOGUE=dict(version=PROFILE,schema=bp.BLUEPRINT_SCHEMA['properties']['version']['const'],
 resource_types=bp.TYPE_PAIRS,aliases=bp.ALIASES,
 values={'literal':'JSON scalar with original type. Null region means no single fixed region.',
 'parameter':'parameter names a symbolic input. type describes the input when known. field selects a member. Bind concrete variable types and spellings in the plan.',
 'resource':'resource names the graph node. attribute identifies the observed or required value. Ref is native CloudFormation return semantics, not necessarily an ID.',
 'collections':'count is cardinality. A list, map or per-element binding keeps its source and ordering. Do not infer scalar length or expand an unknown collection.',
 'image_id':'An AMI literal, input or lookup. Preserve region, selector, owners and recency only when authorized.',
 'name':'Literal, parameter or composition. Native block labels are implementation choices unless quoted.',
 'tags':'Case-sensitive map or native Key/Value list. Preserve merge order, symbolic inputs and value types before provider coercion.',
 'constraints':'Separate format, response, baseline, output and state/backend requirements from deployment properties. Native context under inspection is observed only.',
 'unknown':'Missing is not a default. Uninterpreted expressions/intrinsics retain native semantics and need a reviewer. No cross-format equivalence inferred.'},
 units={'retention_in_days':'days','backup_retention_period':'days','period':'seconds','timeout':'seconds for Lambda','memory_size':'MiB for Lambda','allocated_storage':'GiB for RDS','read_capacity':'RCU','write_capacity':'WCU','count':'instances'},
 limitations=['Additive description and structural checks only. Unlisted properties require semantic review.','CloudFormation inspection retains native nested keys and intrinsic expressions. No execution, default expansion or deployability inference.','No production engine capability verified in this checkout.'])
def encode(d):
    return json.dumps(d,ensure_ascii=False,sort_keys=True,allow_nan=False).encode()
def save(path,d):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('xb') as f:f.write(encode(d)+b'\n')
def lines(path):
    return [json.loads(s) for s in path.read_bytes().splitlines()]
def write_lines(path,rows):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('xb') as f:
        for d in rows:f.write(encode(d)+b'\n')
def read(p):return json.loads(p.read_bytes())
def check_manifest(root,name,pin):
    raw=(root/name).read_bytes()
    assert sha(raw)==pin
    for path,h in json.loads(raw).items():
        p=root/path
        assert p.resolve().is_relative_to(root) and p.is_file() and sha(p.read_bytes())==h,path
def inputs():
    check_manifest(BANK,'content-manifest.json',PIN)
    check_manifest(F01,'metadata/content-manifest.json',F_PIN)
    check_manifest(REV,'manifest.json',R_PIN)
    seeds={s['id']:s for s in lines(BANK/'seeds.jsonl')}
    old={s['id']:s for s in lines(REV/'metadata/records.jsonl')}
    unused=set(seeds)-{d['source'] for d in old.values()}
    tf=sorted(k for k in unused if seeds[k]['source_format']=='terraform')
    assert read(WORK/'assignments.json')==dict(a=tf[:16],b=tf[16:],cfn=sorted(unused-set(tf)),writer=sorted(k for k,d in old.items() if d['ready'] and not d['code']))
    for k,s in seeds.items():
        for n,c in s['files'].items():
            assert (BANK/'code'/k/n).read_bytes()==c.encode()
    return seeds,old

def inspect_cfn(text):
    """Project all top-level and resource context. Retain intrinsic operands verbatim."""
    parsed=bp.read_source(text,'cloudformation')['parsed']
    context={k:v for k,v in parsed.items() if k!='Resources'}
    resources=parsed['Resources']
    extra={}
    def value(v):
        if isinstance(v,list):return list(map(value,v))
        if not isinstance(v,dict):return v
        if set(v)=={'Ref'}:
            k=v['Ref']
            if k in parsed.get('Parameters',{}):return dict(parameter=k,type=parsed['Parameters'][k]['Type'])
            if k in resources:return dict(resource=k,attribute='Ref')
            if not k.startswith('AWS::'):raise ValueError('Unbound Ref '+k)
        if set(v)=={'Fn::GetAtt'}:
            a=v['Fn::GetAtt']
            obj,field=a.split('.',1) if isinstance(a,str) else a
            if obj not in resources:raise ValueError('Unbound attribute '+obj)
            return dict(resource=obj,attribute=field)
        if any(k.startswith('Fn::') for k in v):return v
        return {k:value(x) for k,x in v.items()}
    observed=[]
    for name,item in resources.items():
        rest={k:v for k,v in item.items() if k not in ['Properties','Type']}
        if rest:extra[name]=rest
        props=item.get('Properties',{})
        translated={bp.property_name(k):value(v) for k,v in props.items()}
        if len(translated)!=len(props):raise ValueError('Ambiguous property alias')
        deps=item.get('DependsOn',[])
        observed.append(dict(id=name,type=bp.NATIVE_TYPES[item['Type']],operation='reference',properties=translated,depends_on=[deps] if isinstance(deps,str) else deps))
    return observed,dict(template_context=context,resource_context=extra)

def checked_delta(before,after):
    ops=jsonpatch.make_patch(before,after).patch
    if encode(jsonpatch.apply_patch(before,ops))!=encode(after):raise ValueError('Lossy patch')
    return ops

def scoped_change(before,after,allowed):
    changes=checked_delta(before,after)
    if not changes or any(op['op']!='replace' or op['path'] not in allowed for op in changes):
        raise ValueError('Unexpected context or baseline change')
    for path,values in allowed.items():
        if encode([bp.pointer_get(before,path),bp.pointer_get(after,path)])!=encode(values):
            raise ValueError('Expected change missing')
    return changes

def views(row):
    student,gold,files=row['student'],row['gold'],row.get('files',{})
    bp.validate_blueprint(gold,student['conversation'],student['files'])
    assert student['file_sources']==['file:'+n for n in student['files']]
    assert all(t['source_id']=='turn:'+str(i) for i,t in enumerate(student['conversation']))
    assert gold['ready'] or not files
    def view(x,y):return dict(id=row['id'],input=x,target=y)
    out={TASKS[0]:view(student,gold)}
    if gold['intent']=='inspect' or (gold['ready'] and not files):return out
    if files:target=dict(status='ready',files=files)
    else:
        assert any(q['blocking'] for q in gold['questions'])
        target=dict(status='needs_clarification',files={},questions=gold['questions'])
    out[TASKS[1]]=view(student,target)
    out[TASKS[2]]=view(dict(blueprint=gold,files=student['files']),target)
    return out

def adapter(gold):
    return dict(version='catalog-projection.d01.1',engine_support='UNVERIFIED',contract=PROFILE,
        projection={k:v for k,v in gold.items() if k not in ['version','evidence']},
        evidence_sha256=sha(encode(gold['evidence'])),capability_limits=CATALOGUE['limitations'])

TF_HASHES={'terraform':'dbfef0be43ba2117481be510d3b83a2d8cdfa6ae7ec69c5aeb04b3947956ff7e','terraform-provider-aws_v6.36.0_x5':'6d6a1e9d5392bca741afea107fb4dfc7043a8f433ad7bb9f6822dde1cbeec031'}
def native_binding(row,proof):
    ctx=dict(project={n:sha(c.encode()) for n,c in row['files'].items()},files=row['student']['files'],
        fact_sha256=sha(encode({k:v for k,v in row['gold'].items() if k!='evidence'})),plan_sha256=sha(encode(row['plan'])),
        native_script_sha256=sha((HERE/'native.py').read_bytes()),tool_hashes=TF_HASHES)
    assert proof['context']==ctx and proof['context_sha256']==sha(encode(ctx))
    assert proof['status']=='PASS' and row['id'] in proof['ids'] and proof['sha256']==ctx['project']['main.tf']
    assert [c['command'] for c in proof['commands']]==[['terraform','fmt','-check'],['terraform','init','-input=false','-backend=false','-plugin-dir=/tmp/mirror'],['terraform','validate','-json']]
    for c in proof['commands']:
        assert c['exit']==0 and sorted([c['stdout_sha256'],c['stderr_sha256']])==sorted([sha(b''),sha(c['output'].encode())])
    assert json.loads(proof['commands'][-1]['output'])['valid'] is True
    return proof['context_sha256']

def seal_shard(name,rows,seeds,stage='first'):
    root=WORK/stage/name
    assert not root.exists()
    records=[]
    for r in rows:
        sid=r['source']
        seed=seeds[sid]
        if r['origin']=='original_pair':
            req=seed['source_request']
            assert r['student']['conversation'][0]['content']==req['instruction']+'\n\n'+req['input']
        if name in ('a','b','writer'):assert not r['student']['files']
        if name=='cfn':
            assert r['student']['files']==seed['files']
            assert inspect_cfn(next(iter(seed['files'].values())))==(r['gold']['observed_resources'],r['gold']['constraints'])
        record={**r,'profile_sha256':sha(encode(CATALOGUE)),'source_sha256':sha(encode(seed))}
        record.update(views=views(r),catalog=adapter(r['gold']))
        records.append(record)
    assert len({r['id'] for r in records})==len(records)
    write_lines(root/'records.jsonl',records)
    save(root/'catalogue.json',CATALOGUE)
    manifest={k:sha((root/k).read_bytes()) for k in ['records.jsonl','catalogue.json']}
    save(root/'manifest.json',manifest)
    print(stage,name,len(rows),sha((root/'manifest.json').read_bytes()))

def create(name):
    seeds,old=inputs()
    assigned=read(WORK/'assignments.json')
    raw=lines(WORK/name/'rows.jsonl')
    if name=='writer':
        assert sorted(r['id'] for r in raw)==assigned[name]
        for r in raw:
            prev=old[r['id']]
            r.update({k:prev[k] for k in ['student','gold','origin','scenario','language','source']})
            r['revision']=3
            r['alignment']={k:r.pop(k) for k in ['analysis','unmet_in_reference','extra_in_reference']}
            r['alignment']['bindings']=r['plan']['bindings']
            if r['proof']:
                p=WORK/name/r['proof']
                assert p.resolve().is_relative_to(WORK/name)
                r['native_binding']=native_binding(r,read(p))
                r['proof_sha256']=sha(p.read_bytes())
                r['alignment']['patch']=checked_delta(seeds[r['source']]['files'],r['files'])
            else:
                r['quarantine_sha256']=sha(encode(r['files']))
                r['files']={}
                r['plan']=None
    else:
        assert sorted((r['source'],r['language']) for r in raw)==[(s,l) for s in assigned[name] for l in ['en','vi']]
        for r in raw:r.update(revision=1,files={},plan=None)
    seal_shard(name,raw,seeds)

if __name__=='__main__':
    for name in sys.argv[1:]:create(name)
