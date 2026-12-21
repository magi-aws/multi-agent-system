"""Partial G02 case packets. Admission applies only to inspected task views."""
from pathlib import Path
from collections import Counter
import csv
import tempfile
import subprocess
import jsonpatch
from expansion import (WORK,OUT,BANK,TASKS,HERE,views,encode,save,read,lines,checked_delta,write_lines,bp)
from d01_packet import (put,table,seal,CHECKLIST,ROW_KEYS,rights,groups,NA)
from d01_integrate import h,digest,verify_inputs,decisions,project_hash
from d01_review import load,SEMANTIC
from g02_holds import triage, TRIAGE_PIN
from g02_batch import (validate_response,verify_original,verify_log,D02_PIN,D02,ADOPT_PIN,PROFILE)
import g02_batch

def checked(stage,name,pin):
    rows=load(stage,name,pin)
    d=decisions(stage,name,pin)
    more=lines(WORK/'decisions'/stage/(name+'.semantic.jsonl'))
    for r,entry in zip(rows,more,strict=True):
        case=d[r['id']]
        assert entry['reviewer']==case['reviewer'] and entry['record_sha256']==digest(r) and entry['id']==r['id']
        assert set(entry['semantic'])==set(SEMANTIC)
        assert case['reviewer']!='NOT_REVIEWED' and case['reviewed_at']
        assert all(status in CHECKLIST['status_values'] and reason for status,reason in entry['semantic'].values())
        case['semantic']=entry['semantic']
    return rows,d

def proof_check(stage,name,rows):
    projects={r['source'] for r in rows if r['files']}
    if not projects:return
    folder=WORK/stage/(name+'-proofs')
    profile=read(folder/'profile.json')
    formats={r['gold']['output_format'] for r in rows if r['files']}
    if formats=={'terraform'}:
        import g04_native
        for sid in projects:
            pair=[r for r in rows if r['source']==sid and r['files']]
            path=folder/(sid+'.json')
            g04_native.verify(read(path),pair,profile)
            for r in pair:
                assert r['native_status']=='PASS' and r['native_proof']=='native/'+path.name
                assert r['native_proof_sha256']==h(path)
        return
    assert formats=={'cloudformation'}
    assert profile['script_sha256']==h(HERE/'g02_batch.py')
    assert profile['environment_sha256']==h(HERE/'native_safe.py')
    assert profile['runner_sha256']==h(HERE/'cfn_adoption.py')
    assert profile['package_sha256']==read(D02/'profile.json')['package_files_sha256']
    assert profile['wheel_sha256']==read(D02/'profile.json')['official_wheel_sha256']
    for sid in projects:
        pair=[r for r in rows if r['source']==sid and r['files']]
        path=folder/(sid+'.json')
        proof=read(path)
        verify_log(proof,pair,profile)
        for r in pair:
            assert r['native_proof_sha256']==h(path) and r['native_status']=='PASS'
            assert r['native_proof']=='native/'+path.name
            assert r['plan'] and r['gold']['ready']
            if name=='adopt':
                validate_response(r)
                assert r['student']['files']==r['files']
                assert r['catalog']['projection']['constraints']['response_contract']==r['plan']['bindings']['response_contract']
            elif r['student']['files']:
                assert jsonpatch.apply_patch(r['student']['files'],r['alignment']['patch'])==r['files']

def case_checks(r,decision,delta,lic):
    i=r['id']
    g=r['gold']
    assert r['views']==views(r)
    checks={}
    def add(key,status,reason,*evidence):
        assert key not in checks and status in CHECKLIST['status_values'] and reason
        checks[key]=dict(check_id=key,status=status,applicable=status!=NA,reason=reason,evidence=list(evidence) or ['metadata/records.jsonl#'+i])
    add('SRC01','PASS','Rechecked original bank manifest and seed digest '+r['source_sha256'],'provenance/'+r['source']+'/seed.json')
    add('SRC02','PENDING',lic['evidence']+'. No training clearance.','provenance/'+r['source']+'/rights.json')
    add('SRC03','PASS',r['origin']+' derived from '+r['source']+'. Original seed remains distinct.')
    add('SRC04','PENDING','Inherit source exclusions. Additional semantic screening and IaCGen unresolved.','metadata/split-audit.json')
    for key,(status,reason) in decision['semantic'].items():
        add(key,status,reason,'metadata/records.jsonl#'+i,'metadata/source-alignment.jsonl#'+i,'metadata/final-semantic.jsonl#'+i)
    add('I01','PASS','Revalidated magi.aws-blueprint.v1 and readiness constraints.')
    add('I02','PASS',str(len(g['evidence']))+' evidence pointers checked against visible input. Conflict quotes checked separately.')
    for key,present,reason in [
        ('I04',len(r['student']['conversation'])>1,'Single-turn adoption with no earlier state.'),
        ('I05',bool(g['conflicts']),'No competing user values.'),
        ('I06',bool(g['proposals']),'No unaccepted suggestion.')]:
        if present:
            state=next(x for x in decision['checks'] if x['check_id']=='state')
            add(key,state['status'],state['reason'])
        else:add(key,NA,reason)
    if r['files'] and r['student']['files']:
        add('C04','PASS','Verified full attachment and response equality.' if r['files']==r['student']['files'] else 'Replayed scope patch on complete visible baseline and compared full output.')
    else:add('C04',NA,'There is no emitted baseline edit.')
    if r['files']:
        tool='Terraform fmt/init (backend disabled)/validate' if g['output_format']=='terraform' else 'cfn-lint'
        add('C06','PASS',f'Verified bound {tool}, whole project, both input contexts and command logs.',r['native_proof'])
    else:add('C06',NA,'Blocked requirement, no code emitted.')
    add('V01','PASS','Regenerated task inputs and compared actual serialized views against the allowed turn, file and blueprint sets.')
    if r['files']:add('V02',NA,'Ready with physical target.')
    else:
        assert not g['ready'] and g['questions'] and not r['plan']
        add('V02','PASS','Each blocked writer returns exactly the required questions and no files.')
    add('V03','PASS','Index, summary, files, views and reviews rechecked by ID.','index.csv','blueprint_summary.csv')
    add('R02','PASS',delta['reason'],'metadata/repair-ledger.jsonl#'+i)
    assert set(checks)==set(ROW_KEYS)
    return [checks[k] for k in ROW_KEYS]

def check_contexts(record,initial,final):
    a,b=(review['reviewer_runtime'] for review in (initial,final))
    assert all(ctx['context_id'].strip() and ctx['source'].strip() for ctx in (a,b))
    assert a['context_id']!=b['context_id']
    assert b['context_id'] not in a.get('known_g02_vm_context_ids',[])
    if 'creator_runtime' in record:
        creator=record['creator_runtime']
        assert creator['source'] and creator['context_id'] not in (a['context_id'],b['context_id'])

def export_batch(root,name,initial_pin,final_pin):
    seeds,_=verify_inputs()
    lic=rights(seeds)
    holds=triage()["sources"]
    group=groups(seeds,read(WORK/'shapes/audit.json'))
    if name=='adopt':
        assert initial_pin==ADOPT_PIN
        assert verify_original()==load('g02_first',name,initial_pin)
    parents,first=checked('g02_first',name,initial_pin)
    rows,last=checked('g02_final',name,final_pin)
    proof_check('g02_final',name,rows)
    assert len(rows)==len({r['id'] for r in rows})
    meta=root/'metadata'
    checks=[];ledger=[];idx=[];summ=[];cases=[];seen=set()
    for parent,r in zip(parents,rows,strict=True):
        i=r['id'];s=r['source'];g=r['gold'];u=r['student'];d=last[i]
        assert parent['id']==i and parent['source']==s and digest(seeds[s])==r['source_sha256']
        assert first[i]['reviewer']!=d['reviewer']
        if name!='adopt':
            check_contexts(r,first[i],d)
            assert first[i]['verdict']=='PASS' or r['revision']>parent['revision']
            assert d['verdict']=='PASS' and not d['issues']
            assert all(v['serialized'] and v['status']=='PASS' for v in d['task_availability'].values())
            for k,(status,reason) in d['semantic'].items():
                assert status==(NA if not r['files'] and k in ('C02','C03','C05') else 'PASS')
            assert all(c['status']=='PASS' for c in d['checks'])
        assert d['record_revision']==r['revision']
        assert digest(r['files'])==digest(parent['files']) or r['revision']>parent['revision']
        patch=checked_delta(parent,r)
        assert not patch or r['revision']>parent['revision']
        assert digest(jsonpatch.apply_patch(parent,patch))==digest(r)
        delta=dict(id=i,old=digest(parent),new=digest(r),patch=patch,reason=('No changes after first review.' if not patch else
             'Add explicit return notation, filename, parameter authority and original template limitations. Rebind both language contexts.' if name=='adopt' else r['revision_reason']))
        ledger.append(delta)
        if s not in seen:
            save(root/'provenance'/s/'disposition.json',holds[s])
            save(root/'provenance'/s/'seed.json',seeds[s]);save(root/'provenance'/s/'rights.json',lic[s]);seen.add(s)
        save(root/'input'/(i+'.json'),u)
        text='\n\n'.join(t['role']+' — '+t['content'] for t in u['conversation'])
        put(root/'input'/(i+'.txt'),text)
        for filename,code in u['files'].items():put(root/'input'/i/filename,code)
        save(root/'blueprint'/(i+'.json'),g)
        save(root/'catalog'/(i+'.json'),r['catalog'])
        if r['files']:
            save(root/'plan'/(i+'.json'),r['plan'])
            for filename,code in r['files'].items():put(root/'code'/i/filename,code)
        review=dict(d,scope='available tasks only',accepted=False,training_ready=False,
            checks=case_checks(r,d,delta,lic[s]),initial_decision_sha256=digest(first[i]))
        cases.append(review)
        save(root/'review'/(i+'.json'),review)
        paths={key:key+'/'+i+'.json' for key in ['input','blueprint','catalog','review']}
        types=','.join(sorted({res['type'] for res in g['resources']}))
        idx.append(dict(id=i,source=s,revision=r['revision'],lineage=group[s],disposition=holds[s]['disposition'],split='pending',origin=r['origin'],language=r['language'],scenario=r['scenario'],format=g['output_format'],types=types,ready=g['ready'],accepted=False,review_status=d['verdict'],**paths,code='code/'+i+'/' if r['files'] else '',plan='plan/'+i+'.json' if r['plan'] else '',native=r.get('native_proof',''),**{t:v['status'] for t,v in d['task_availability'].items()},input_text=text))
        summ.append(dict(id=i,types=types,ready=g['ready'],questions=len(g['questions']),conflicts=len(g['conflicts']),proposals=len(g['proposals']),blueprint=paths['blueprint']))
    table(root/'index.csv',idx);table(root/'blueprint_summary.csv',summ)
    write_lines(meta/'records.jsonl',rows);write_lines(meta/'case-review.jsonl',cases)
    write_lines(meta/'repair-ledger.jsonl',ledger)
    write_lines(meta/'source-alignment.jsonl',[dict(id=r['id'],source=r['source'],**r['alignment']) for r in rows])
    for task in TASKS:write_lines(root/'views/pending'/(task+'.jsonl'),[r['views'][task] for r in rows if task in r['views']])
    for stage in ['g02_first','g02_final']:
        path=WORK/stage/name
        for file in ('records.jsonl','manifest.json','catalogue.json'):
            put(root/'history'/stage/file,(path/file).read_bytes())
        for suffix in ['.jsonl','.semantic.jsonl']:
            f=WORK/'decisions'/stage/(name+suffix)
            put(root/'history'/stage/f.name,f.read_bytes())
    put(meta/'final-semantic.jsonl',(WORK/'decisions/g02_final'/(name+'.semantic.jsonl')).read_bytes())
    native=WORK/'g02_final'/(name+'-proofs')
    if native.exists():
        for f in native.glob('*.json'):put(root/'native'/f.name,f.read_bytes())
        if any(r['files'] and r['gold']['output_format']=='cloudformation' for r in rows):
            put(root/'native/package-files.json',(D02/'native-tool-package-files.json').read_bytes())
    if name=='adopt':
        for rel in [*read(D02/'content-manifest.json'),'content-manifest.json']:
            put(root/'history/controller'/rel,(D02/rel).read_bytes())
    save(meta/'split-audit.json',dict(triage_sha256=TRIAGE_PIN,holds={s:group[s] for s in sorted(seen)},split=None,independent_groups=0,exclusion_audit='See G02 source dispositions. Derived cases inherit every parent hold.'))
    save(meta/'final-double-check.json',dict(rows={d['record_id']:digest(d) for d in cases},first=initial_pin,final=final_pin,human_review=False))
    report=dict(batch=name,rows=len(rows),sources=len(seen),additional_groups=0,accepted=0,training_ready=False,benchmark_allowed=False,
        native_projects=len({digest(r['files']) for r in rows if r['files']}),ready=sum(r['gold']['ready'] for r in rows),
        outcomes=Counter(d['verdict'] for d in cases),task_decisions=Counter(v['status'] for d in cases for v in d['task_availability'].values()),
        original_d02_manifest=D02_PIN if name=='adopt' else None,first_pin=initial_pin,final_pin=final_pin,
        source_commit=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip())
    all_pass=all(case['verdict']=='PASS' for case in cases)
    global_status={
        'R01':('PASS' if all_pass else 'PENDING','Review history and per-direction outcomes under history/ and metadata/.'),
        'R03':('PASS' if all_pass else 'PENDING','Final hash-bound reviews by a different reviewer.'),
        'R04':('PASS','Machine-assisted review only. No human decisions inferred.'),
        'D01':('PENDING','Source holds inherited. Resolve open semantic and project-family leads.'),
        'D02':('PENDING','No split or leakage clearance.'),
        'D03':('PENDING','Exclude preview exposure and benchmark lineages. IaCGen remains open.'),
        'D04':('PENDING','No split-level coverage measured.'),
        'D05':('PASS','Zero accepted. This supplement adds no independent groups.'),
        'F01':('PENDING','No freeze. Content hashes are for private inspection.'),
        'F02':('PENDING','Controller publication pending.'),
        'F03':('PENDING','Download verification pending.'),
        'F04':('PASS','Scope in README.md, index.csv, source holds and metadata/dataset-audit.json.')}
    gates=[]
    for spec in CHECKLIST['checks']:
        code=spec['id']
        if code in global_status:
            status,reason=global_status[code]
        else:
            tallies=Counter(v['status'] for case in cases for v in case['checks'] if v['check_id']==code)
            assert sum(tallies.values())==len(rows)
            status=next(s for s in ['FAIL','PENDING','PASS',NA] if tallies[s])
            reason='Per-case evidence in metadata/case-review.jsonl. '+str(dict(tallies))
        gates.append(dict(check_id=code,status=status,reason=reason))
    assert len(gates)==40
    report['gates']=Counter(g['status'] for g in gates)
    table(root/'gates.csv',gates)
    save(meta/'dataset-audit.json',report)
    save(meta/'checklist.json',CHECKLIST)
    put(root/'README.md',f"""# G02 private review supplement

{len(rows)} synthetic descendants from {len(seen)} bank sources. No new independent groups. No accepted examples, frozen splits or permission for training or formal benchmarking. Inherit source and benchmark holds from the D01 packet and G02 triage. See the paired D01 evidence folders for grants and notices. Pending views are for review only. Use an actual predicted blueprint for any future diagnostic pipeline.

See index.csv for current task decisions. Review history and candidate flags in older records describe their own stages. All native findings are static. No deployment or application execution was tested. Original code-only template behavior can include unsafe or obsolete settings. An explicitly adopted file must remain unchanged outside requested edits.
""")
    verify_packet(root,rows)
    return report

def verify_packet(root,rows):
    records={r['id']:r for r in rows}
    def index(file):
        with (root/file).open(encoding='utf-8-sig',newline='') as f:
            items=list(csv.DictReader(f))
        assert len(items)==len(records) and set(records)=={r['id'] for r in items}
        return {r['id']:r for r in items}
    idx=index('index.csv');summ=index('blueprint_summary.csv')
    assert lines(root/'metadata/records.jsonl')==rows
    decisions=read(root/'metadata/final-double-check.json')
    orig={r['id']:r for r in lines(root/'history/g02_first/records.jsonl')}
    deltas=lines(root/'metadata/repair-ledger.jsonl')
    assert len(deltas)==len(rows) and {r['id'] for r in deltas}==set(records)
    for delta in deltas:
        i=delta['id']
        assert digest(orig[i])==delta['old']
        assert digest(jsonpatch.apply_patch(orig[i],delta['patch']))==delta['new']==digest(records[i])
    for i,r in records.items():
        paths=idx[i]
        assert paths['blueprint']==summ[i]['blueprint']
        assert read(root/paths['input'])==r['student']
        assert read(root/paths['blueprint'])==r['gold']
        assert read(root/paths['catalog'])==r['catalog']
        review=read(root/paths['review'])
        assert digest(review)==decisions['rows'][i]
        assert review['record_sha256']==digest(r)
        assert all(review['task_availability'][t]['status']==paths[t] for t in TASKS)
        for n,code in r['student']['files'].items():
            assert (root/'input'/i/n).read_bytes()==code.encode()
        if r['files']:
            assert read(root/paths['plan'])==r['plan'] and h(root/paths['native'])==r['native_proof_sha256']
            assert {p.name:p.read_bytes().decode() for p in (root/paths['code']).iterdir()}==r['files']
        else:
            assert not paths['plan'] and not paths['native'] and not (root/'code'/i).exists()
    for task in TASKS:
        assert lines(root/'views/pending'/(task+'.jsonl'))==[views(r)[task] for r in rows if task in r['views']]

def deliver(name,first_pin,final_pin):
    label='paired-d02' if name=='adopt' else 'paired-'+name
    assert not (OUT/label).exists() and not (OUT/(label+'.zip')).exists()
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        root=Path(tmp)/label
        audit=export_batch(root,name,first_pin,final_pin)
        artifact=seal(root)
        root.rename(OUT/label)
        archive=OUT/(label+'.zip')
        root.with_suffix('.zip').rename(archive)
        artifact['zip']=str(archive)
        save(OUT/(label+'-result.json'),dict(audit=audit,**artifact))
        print(artifact,audit)

if __name__=='__main__':
    import sys
    assert __debug__ and not subprocess.check_output(['git','status','--porcelain'])
    deliver(*sys.argv[1:])
