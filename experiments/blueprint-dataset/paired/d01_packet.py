"""Recheck and package private D01 decisions and an indexed, immutable F01 parent."""
from pathlib import Path
from collections import Counter
import csv
import json
import shutil
import subprocess
import sys
import zipfile
import jsonpatch
from expansion import (WORK,BASE,BANK,OUT,F01,F_PIN,R_PIN,PIN,HERE,TASKS,CATALOGUE,
    bp,checked_delta,encode,lines,read,save,write_lines,sha,views,check_manifest)
from d01_integrate import (FIRST,INTEGRATED,R,H,N,E,PINS_ROOT,assemble,decisions,
                            digest,h,load,verify_inputs,project_hash)
from d01_review import SEMANTIC

CHECKLIST=read(HERE.parent/'dataset-quality-checklist-v1.json')
ROW_KEYS=[c['id'] for c in CHECKLIST['checks']][:27]+['R02']
NA='NOT_APPLICABLE'

def pending_final(row,prior):
    """Explicit missing-review coverage; never write a synthetic reviewer verdict."""
    reason='Final independent review has not completed. Prior task-level evidence is retained separately.'
    tasks={task:dict(status='PENDING' if task in row['views'] else NA,reason=reason,
        serialized=task in row['views'],sha256=digest(row['views'][task]) if task in row['views'] else None)
        for task in TASKS}
    review=dict(record_id=row['id'],record_revision=row['revision'],record_sha256=digest(row),
        input_sha256=digest(row['student']),blueprint_sha256=digest(row['gold']),
        reference_code_hashes=project_hash(row),task_view_hashes={t:v['sha256'] for t,v in tasks.items()},
        reviewer='NOT_REVIEWED',review_run='controller-pending-coverage',review_context='not-executed',
        model=None,human_review=False,reviewed_at=None,verdict='PENDING',
        issues=[dict(code='FINAL_REVIEW_MISSING',reason=reason)],checks=[],task_availability=tasks,
        prior_available_decision_sha256=digest(prior),final_review_complete=False)
    semantic={key:[NA if key in ('C02','C03','C05') and not row['files'] and not row['gold']['ready'] else 'PENDING',reason]
        for key in SEMANTIC}
    detail=dict(id=row['id'],record_sha256=digest(row),reviewer='NOT_REVIEWED',semantic=semantic)
    return review,detail

def put(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('xb') as f:f.write(data if isinstance(data,bytes) else data.encode())

def table(path,rows):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('x',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

def rights(seeds):
    initial=read(R/'source-rights-audit.json')
    history=read(H/'source-rights-history.json')
    assert history['original_bank_manifest_sha256']==initial['source_bank_manifest_sha256']==PIN
    assert history['original_r01_sha256']==h(R/'source-rights-audit.json')
    rows={r['source']:r for r in initial['sources']}
    assert set(rows)==set(seeds)
    result={}
    later={r['source']:r for r in history['sources']}
    for k,row in rows.items():
        supplement=later.get(k)
        selected=supplement if supplement and supplement['status']!='PENDING' else row
        assert selected.get('original_source_sha256',row['dataset_provenance']['source_code_sha256'])==seeds[k]['provenance']['source_code_sha256']
        match=selected['status']=='MATCHED_CODE_AND_PINNED_GRANT_EVIDENCE'
        result[k]=dict(source=k,evidence=selected['status'],comparison=selected.get('code_match'),
            revision=selected.get('recovered_upstream_commit') or selected.get('resolved_upstream_commit'),
            grant_matched=match,eligible=False,reason='Clearance and exclusions pending' if match else 'Ineligible. Missing upstream grant or unmatched revision.',
            r01=row,r02=supplement)
    assert sum(x['grant_matched'] for x in result.values())==71
    return result

def groups(seeds,shapes):
    old=read(F01/'metadata/duplicate-report.json')['conservative_hold_together']['groups']
    links=read(WORK/'duplicates.json')['provisional'].copy()
    assert set(links)==set(seeds)
    def join(x,y):
        a,b=sorted((links[x],links[y]))
        for k in links:
            if links[k]==b:links[k]=a
    for k,v in old.items():join(k,v.split(':',1)[1])
    # Exact equivalence and same project hold together. Weaker matches stay open.
    for lead in shapes['internal_leads']:
        if set(lead['reasons']) & {'raw','parsed','repository','template'}:
            join(*(shapes['programs'][x]['source'] for x in lead['pair']))
    return links

def ledger(before,row):
    assert before['student']==row['student'] and before['gold']==row['gold']
    delta=checked_delta(before,row)
    assert digest(jsonpatch.apply_patch(before,delta))==digest(row)
    assert (row['revision']>before['revision'])==bool(delta)
    return dict(id=row['id'],from_revision=before['revision'],to_revision=row['revision'],
                before_sha256=digest(before),after_sha256=digest(row),patch=delta,
                reason=('No change' if not delta else
                'Reinstate caller-owned Lambda packaging with archive profile and updated proof and limits' if 'n01_evidence' in row else
                'Complete the AMI lookup plan and attach a new static proof' if 'data.aws_ami.server' in row['plan']['bindings'].get('helpers',{}) else
                'Attach reviewed project and static context' if not before['files'] else
                'Bind whole project and bilingual context. Preserve implementation limits.'))

def checked_case(row,review,details,seed,license_row,holds,change):
    i=row['id']
    g=row['gold']
    student=row['student']
    assert details['record_sha256']==digest(row) and details['reviewer']==review['reviewer'] and details['id']==i
    assert len(student['conversation'])==1 and student['conversation'][0]['role']=='user'
    assert not g['conflicts'] and not g['proposals'] and g['intent'] in ('inspect','create')
    assert views(row)==row['views'] and digest(seed)==row['source_sha256']
    assert set(details['semantic'])==set(SEMANTIC)
    checks={}
    def add(key,status,reason,*evidence):
        assert status in CHECKLIST['status_values'] and reason and evidence and key not in checks
        checks[key]=dict(check_id=key,status=status,applicable=status!=NA,reason=reason,evidence=list(evidence))
    src='provenance/'+row['source']+'/'
    rec='metadata/records.jsonl#'+i
    add('SRC01','PASS','Bank manifest and original source bytes match '+row['source_sha256'],src+'seed.json','metadata/construction-recheck-manifest.json')
    add('SRC02','PENDING',license_row['evidence']+'. '+license_row['reason'],src+'rights.json')
    if seed['source_format']=='terraform':
        assert row['origin']==('original_pair' if row['language']=='en' else 'translation')
        assert not student['files']
        if row['language']=='en':
            req=seed['source_request']
            assert student['conversation'][0]['content']==req['instruction']+'\n\n'+req['input']
    else:
        assert row['origin'].startswith('code_only_synthetic') and student['files']==seed['files']
    add('SRC03','PASS',row['origin']+' from '+row['source']+' in '+row['language']+'. Upstream authorship is not inferred.',rec,src+'seed.json')
    add('SRC04','PENDING',f'{holds} external comparison leads for source and descendants. Unparsed exclusions and IaCGen remain open.','metadata/duplicate-report.json')
    for k,(status,reason) in details['semantic'].items():
        paths=[rec,'blueprint/'+i+'.json','input/'+i+'.json']
        if k=='G02' or k.startswith('C'):paths.extend([src+'seed.json','metadata/source-alignment.jsonl#'+i])
        if row['files'] and k.startswith('C'):paths.extend(['plan/'+i+'.json','code/'+i+'/main.tf'])
        add(k,status,reason,*paths)
    add('I01','PASS','Validated against '+g['version']+' including readiness and dependency closure.','metadata/schema.json',rec)
    add('I02','PASS',f"{len(g['evidence'])} pointers resolve and every quote occurs in its visible user turn or attachment.",rec)
    add('I04',NA,'Only one user turn, with no earlier open question or correction.',rec)
    add('I05',NA,'No competing requirements in this turn.',rec)
    add('I06',NA,'No assistant turns or proposals.',rec)
    add('C04',NA,'No modification request or adopted edit baseline.',rec)
    if row['files']:
        ctx=row['native']
        assert ctx['status']=='PASS' and ctx['binding_sha256']==digest(ctx['context'])
        assert ctx['context']['project']==project_hash(row)
        assert jsonpatch.apply_patch(seed['files'],row['alignment']['patch'])==row['files']
        add('C06','PASS','Pinned fmt, backend-disabled initialization and validation matched binding '+ctx['binding_sha256'],'native/'+i+'.json',rec)
    else:
        assert not g['ready'] and not row['plan']
        add('C06',NA,'No project for '+row['scenario']+'.',rec)
    v=review['task_availability']
    add('V01','PASS','Regenerated and compared each available serialized input. Requirement-only views have no hidden references. Blueprint writer receives gold and authorized files only.',rec,'metadata/task-verdicts.jsonl')
    if g['ready']:add('V02',NA,'Ready with a project, outside negative and inspection cases.',rec)
    elif g['intent']=='inspect':
        assert set(row['views'])=={TASKS[0]}
        add('V02','PASS','Inspection has no desired project or writer view.',rec)
    else:
        for task in TASKS[1:]:
            assert row['views'][task]['target']==dict(status='needs_clarification',questions=g['questions'],files={})
        add('V02','PASS','Both blocked writers retain blocking questions and empty file maps.',rec)
    add('V03','PASS','Index, summary, student, blueprint, plan, files and serialized views compared on export and ZIP round trip.','index.csv','blueprint_summary.csv',rec)
    add('R02','PASS',change['reason']+'. Replayed delta and compared the final record digest.','metadata/repair-ledger.jsonl#'+i)
    assert set(checks)==set(ROW_KEYS)
    return dict(review,checks=[checks[k] for k in ROW_KEYS],scope='available semantic views only',
                training_ready=False,accepted=False,semantic_notes=review['checks'],
                plan_sha256=digest(row['plan']) if row['plan'] else None,alignment_sha256=digest(row['alignment']))

def collect(seeds,lic,shapes,allow_pending_final=False):
    result=[]
    hits=Counter(shapes['programs'][x['pair'][0]]['source'] for x in shapes['external_holds'])
    for name,pin in INTEGRATED.items():
        before=load('first',name,FIRST[name])
        rows=load('final',name,pin)
        assert rows==assemble(name,seeds)==load('integrated',name,pin)
        initial=decisions('first',name,FIRST[name])
        middle=decisions('integrated',name,pin) if name in ['a','b'] else initial
        final_path=WORK/'decisions/final'/(name+'.jsonl')
        semantic_path=WORK/'decisions/final'/(name+'.semantic.jsonl')
        missing=not final_path.exists() and not semantic_path.exists()
        if missing and allow_pending_final:
            waiting=[pending_final(row,middle[row['id']]) for row in rows]
            final={row['id']:review for row,(review,_) in zip(rows,waiting,strict=True)}
            details=[detail for _,detail in waiting]
        else:
            final=decisions('final',name,pin)
            details=lines(semantic_path)
        for old,row,detail in zip(before,rows,details,strict=True):
            i=row['id']
            assert row['source']==old['source'] and i==old['id']
            if missing:
                assert allow_pending_final and final[i]['verdict']=='PENDING' and final[i]['reviewer']=='NOT_REVIEWED'
            else:
                assert final[i]['reviewer'] not in {initial[i]['reviewer'],middle[i]['reviewer'],'alpha','beta','writer','root'}
            assert initial[i]['verdict']==middle[i]['verdict']=='PASS'
            change=ledger(old,row)
            change.update(first_decision_sha256=digest(initial[i]),integrated_decision_sha256=digest(middle[i]) if middle is not initial else None)
            s=row['source']
            case=checked_case(row,final[i],detail,seeds[s],lic[s],hits[s],change)
            result.append((row,change,case))
    assert len(result)==len({r['id'] for r,_,_ in result})==116
    return result

def report(cases,shapes,lic,group):
    counts=Counter(v['status'] for r in cases for v in r['task_availability'].values())
    gates=[]
    others={
        'R01':('PASS' if all(x['verdict']=='PASS' for x in cases) else 'PENDING','Initial and final hashes and all serialized direction decisions in decisions/ and case-review.jsonl.'),
        'R03':('PASS' if all(x['verdict']=='PASS' for x in cases) else 'PENDING','Final independent reviewer decisions bind all D01 payloads, including unchanged inspections.'),
        'R04':('PASS','Static and semantic statuses are separate. Reviews are agent-authored. No human or training approval.'),
        'D01':('PENDING','Group ledger joins prior holds and all descendants. Internal leads require adjudication.'),
        'D02':('PENDING','No splits assigned or serialized split overlap test.'),
        'D03':('PENDING','IaCGen coverage incomplete. Preview families barred from untouched tests.'),
        'D04':('PENDING','Only unsplit coverage available. No train, validation or test claims.'),
        'D05':('PASS','Zero accepted and zero audited independent groups. No uncertainty estimates.'),
        'F01':('PENDING','Unfrozen. Content digest is for private review only.'),
        'F02':('PENDING','Local controller publication pending.'),
        'F03':('PENDING','No D01 download verification.'),
        'F04':('PASS','Scope, current decisions, ineligibility and outstanding gates documented in README.md.')}
    for spec in CHECKLIST['checks']:
        key=spec['id']
        if key in others:status,reason=others[key]
        else:
            tally=Counter(x['status'] for c in cases for x in c['checks'] if x['check_id']==key)
            assert sum(tally.values())==len(cases)
            status=next((s for s in ['FAIL','PENDING','PASS',NA] if tally[s]),None)
            reason='See per-ID reasons in metadata/case-review.jsonl. '+str(dict(tally))
        gates.append(dict(check_id=key,status=status,reason=reason))
    return dict(scope='D01 delta only. F01 historical scope and review remain sealed separately.',
                sources=78,matched_grant_evidence=sum(x['grant_matched'] for x in lic.values()),
                rights_unresolved=[s for s,v in lic.items() if not v['grant_matched']],
                d01_reviewed=len(cases),available_semantic_scope=Counter(x['verdict'] for x in cases),
                final_review_pending_ids=[x['record_id'] for x in cases if x.get('final_review_complete') is False],
                final_review_complete_ids=sum(x.get('final_review_complete') is not False for x in cases),
                d01_tasks=counts,d01_code_rows=sum(bool(x['reference_code_hashes']) for x in cases),
                distinct_projects=len({digest(x['reference_code_hashes']) for x in cases if x['reference_code_hashes']}),
                candidates_combined=204,combined_ready=116,combined_blocked=62,combined_inspect=26,
                full_acceptance=0,independent_groups=0,audited_architectures=0,provisional_groups=len(set(group.values())),
                duplicate_screen=shapes['counts'],targets=CHECKLIST['operational_volume_targets'],
                training_ready=False,formal_benchmark_allowed=False,frozen=False,published=False,
                diagnostic=CHECKLIST['diagnostic_pipeline'],checks=gates,gate_counts=Counter(c['status'] for c in gates))

def export(root,commit,allow_pending_final=False):
    assert not root.exists()
    seeds,old=verify_inputs()
    lic=rights(seeds)
    shapes=read(WORK/'shapes/audit.json')
    assert shapes['helper_sha256']==h(HERE/'d01_shapes.py')
    group=groups(seeds,shapes)
    batch=collect(seeds,lic,shapes,allow_pending_final)
    current={r['id']:r for r,_,_ in batch}
    assert len(set(current)&set(old))==28
    allrows={**old,**current}
    assert len(allrows)==204 and {d['source'] for d in allrows.values()}==set(seeds)
    assert Counter('ready' if r['gold']['ready'] else 'inspect' if r['gold']['intent']=='inspect' else 'blocked' for r in allrows.values())==dict(ready=116,blocked=62,inspect=26)
    cases={c['record_id']:c for _,_,c in batch}
    audit=report(list(cases.values()),shapes,lic,group)
    meta=root/'metadata'
    save(meta/'dataset-audit.json',audit)
    save(meta/'checklist.json',CHECKLIST)
    save(meta/'schema.json',bp.BLUEPRINT_SCHEMA)
    save(meta/'catalogue.json',CATALOGUE)
    save(meta/'duplicate-report.json',shapes)
    save(meta/'source-context-audit.json',read(BANK/'source-audit.json'))
    save(meta/'split-audit.json',dict(provisional=group,split=None,excluded=['IaCGen','IaC-Eval','Multi-IaC-Eval'],
        preview_hold=CHECKLIST['preview_exposed_families'],prior_hold=read(F01/'metadata/duplicate-report.json')['conservative_hold_together']['groups'],
        note='Provisional holds only. No untouched tests assigned. All translations and derived views inherit source holds. Review weak matches and historical exposure before freeze.'))
    save(meta/'construction-recheck-manifest.json',dict(source_commit=commit,bank=PIN,revised=R_PIN,f01=F_PIN,
        controller={p.name:v for p,v in PINS_ROOT.items()},n01=h(N/'proof.json'),first=FIRST,integrated=INTEGRATED,final=INTEGRATED,
        creator='Codex agents and controller proposals',reasoning='high workers',model_revision=None,usage_tokens=None,
        external_teacher_calls=0,student_inference_calls=0,schema_sha256=digest(bp.BLUEPRINT_SCHEMA),
        task_sha256=h(HERE.parents[2]/'docs/data/dataset-expansion-task-v2.md'),
        note='Codex session default. No model API calls by this pipeline. Local trace retained outside the packet.'))
    write_lines(meta/'case-review.jsonl',cases.values())
    write_lines(meta/'records.jsonl',current.values())
    write_lines(meta/'source-alignment.jsonl',[dict(id=r['id'],source=r['source'],**r['alignment']) for r in current.values()])
    write_lines(meta/'repair-ledger.jsonl',[x for _,x,_ in batch])
    write_lines(meta/'task-verdicts.jsonl',[dict(id=k,task=t,**v) for k,c in cases.items() for t,v in c['task_availability'].items()])
    save(meta/'final-double-check.json',dict(scope='D01 final-review coverage; missing reviews remain explicitly pending',manifests=INTEGRATED,
        outcomes={i:dict(reviewer=c['reviewer'],record_sha256=c['record_sha256'],views=c['task_view_hashes'],decision_sha256=digest(c),verdict=c['verdict']) for i,c in cases.items()},
        complete=not audit['final_review_pending_ids'],pending_ids=audit['final_review_pending_ids'],
        approval_for_training=False,accepted=0))
    for p in [R,H,E,N]:
        for item in (read(p/'content-manifest.json').keys() | {'content-manifest.json'} if p!=N else ['proof.json','official-SHA256SUMS.txt','validation-project/main.tf']):
            put(root/'evidence'/p.name/item,(p/item).read_bytes())
    for name in FIRST:
        for stage in ['first','integrated','final']:
            for f in ['records.jsonl','catalogue.json','manifest.json']:
                rel=Path(stage)/name/f
                put(root/'history'/rel,(WORK/rel).read_bytes())
    # Follow-on review shards share the workspace but have independent manifests.
    for stage in ('first','integrated','final'):
        for p in (WORK/'decisions'/stage).glob('*.jsonl'):
            if p.name.split('.')[0] in FIRST:
                put(meta/p.relative_to(WORK),p.read_bytes())
    for rel in ['rev_a1/e01.jsonl','rev_b1/e01.jsonl','rev_wc1/n01.jsonl','rev_wc1/semantic.jsonl','duplicates.json','assignments.json','writer/run.json','a/run.json','b/run.json']:
        put(meta/'history'/rel,(WORK/rel).read_bytes())
    for p in (WORK/'writer/attempts').rglob('*.json'):
        put(meta/'history'/p.relative_to(WORK),p.read_bytes())
    for p in (WORK/'supplement').glob('attempt*/*.json'):
        put(meta/'history'/p.relative_to(WORK),p.read_bytes())
    for rel in ['writer/rows.jsonl','a/rows.jsonl','b/rows.jsonl','cfn/rows.jsonl','supplement/proposals.json','supplement/improved.json']:
        put(meta/'history'/rel,(WORK/rel).read_bytes())
    for f in read(F01/'metadata/content-manifest.json').keys() | {'metadata/content-manifest.json'}:
        put(root/'history/F01'/f,(F01/f).read_bytes())
    for f in read(BANK/'content-manifest.json'):
        if f.startswith('collection-evidence/') and not f.endswith('seeds.jsonl'):put(root/'provenance'/f,(BANK/f).read_bytes())
    for sid,seed in seeds.items():
        p=root/'provenance'/sid
        save(p/'seed.json',seed)
        save(p/'rights.json',lic[sid])
        for n,c in seed['files'].items():put(p/n,c)
        if seed.get('source_request'):put(p/'request.txt',(BANK/'input'/(sid+'.txt')).read_bytes())
    table(root/'source-rights.csv',[dict(source=s,repository=seeds[s]['provenance']['repo'],status=x['evidence'],comparison=x['comparison'],revision=x['revision'],eligible=False,reason=x['reason'],rights=f'provenance/{s}/rights.json') for s,x in lic.items()])
    index=[];summary=[];coverage=Counter()
    historic={r['id']:r for r in csv.DictReader((F01/'index.csv').open(encoding='utf-8-sig'))}
    historic_views={t:{r['id']:r for r in lines(F01/'views/pending'/(t+'.jsonl'))} for t in TASKS}
    for t in TASKS:
        rows=[d for k,d in historic_views[t].items() if k not in current]+[d['views'][t] for d in current.values() if t in d['views']]
        write_lines(root/'views/pending'/(t+'.jsonl'),rows)
    for i,d in sorted(allrows.items()):
        g=d['gold'];s=d['source'];st=d['student']
        text='\n\n'.join(t['role']+' — '+t['content'] for t in st['conversation'])
        if i in current:
            files=d['files'];plan=d['plan'];case=cases[i]
            review=case['verdict'];tasks={t:v['status'] for t,v in case['task_availability'].items()}
            save(root/'input'/(i+'.json'),st);put(root/'input'/(i+'.txt'),text)
            for n,c in st['files'].items():put(root/'input'/i/n,c)
            save(root/'blueprint'/(i+'.json'),g)
            save(root/'review'/(i+'.json'),case)
            if files:
                save(root/'plan'/(i+'.json'),plan)
                for n,c in files.items():put(root/'code'/i/n,c)
                proof=BASE/d['native']['evidence']
                assert h(proof)==d['native']['context']['proof_sha256']
                save(root/'native'/(i+'.json'),dict(binding=d['native'],log=read(proof)))
            prefix=''
        else:
            prefix='history/F01/'
            files=d['reference_code'];plan=d['implementation_plan']
            review=historic[i]['review_status'];tasks={t:historic[i][t] for t in TASKS}
        save(root/'catalog'/(i+'.json'),d['catalog'])
        fmt=g['output_format']
        types=','.join(sorted({r['type'] for r in g['resources']+g['observed_resources']}))
        paths={k:prefix+k+'/'+i+'.json' for k in ('input','blueprint','review')}
        paths.update(code=prefix+'code/'+i+'/' if files else '',plan=prefix+'plan/'+i+'.json' if plan else '',
            native=('native/'+i+'.json' if not prefix else prefix+'metadata/native-audit.json') if files else '',
            catalog='catalog/'+i+'.json',source_file='provenance/'+s+'/seed.json',rights='provenance/'+s+'/rights.json')
        index.append(dict(id=i,batch='F01' if prefix else 'D01',revision=d['revision'],source=s,language=d['language'],format=fmt,scenario=d['scenario'],origin=d['origin'],family=seeds[s]['family'],hold_group=group[s],split='pending',entry_point='conversation',types=types,ready=g['ready'],review_status=review,**tasks,**paths,eligible=False,accepted=False,training_ready=False,input_text=text))
        summary.append(dict(id=i,intent=g['intent'],region=g['region'],types=types,resources=len(g['resources']),observed=len(g['observed_resources']),constraints=', '.join(g['constraints']),questions=len(g['questions']),conflicts=len(g['conflicts']),proposals=len(g['proposals']),ready=g['ready'],blueprint=paths['blueprint']))
        coverage[fmt,d['language'],d['scenario'],types,g['ready'],bool(files)]+=1
    table(root/'index.csv',index);table(root/'blueprint_summary.csv',summary)
    table(root/'coverage.csv',[dict(format=f,language=l,scenario=sc,types=t,ready=r,code=c,count=n,split='pending',entry_point='conversation') for (f,l,sc,t,r,c),n in sorted(coverage.items())])
    table(root/'gates.csv',audit['checks'])
    return audit

def verify(root):
    def csv_rows(file):
        with (root/file).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
    idx=csv_rows('index.csv')
    byid={r['id']:r for r in idx}
    summaries=csv_rows('blueprint_summary.csv')
    assert len(idx)==len(byid)==len(summaries)==204
    assert len({r['id'] for r in summaries})==len(summaries)
    assert all(r['blueprint']==byid[r['id']]['blueprint'] for r in summaries)
    assert {r['id'] for r in summaries}==set(byid)
    check_manifest(root/'history/F01','metadata/content-manifest.json',F_PIN)
    for p in PINS_ROOT:check_manifest(root/'evidence'/p.name,'content-manifest.json',PINS_ROOT[p])
    metadata=root/'metadata'
    d01={r['id']:r for r in lines(metadata/'records.jsonl')}
    original={r['id']:r for r in lines(root/'history/F01/metadata/records.jsonl')}
    assert len(d01)==116 and len(original)==116
    for name in FIRST:
        for stage,pin in [('first',FIRST[name]),('integrated',INTEGRATED[name]),('final',INTEGRATED[name])]:
            check_manifest(root/'history'/stage/name,'manifest.json',pin)
    first={r['id']:r for name in FIRST for r in lines(root/'history/first'/name/'records.jsonl')}
    deltas=lines(metadata/'repair-ledger.jsonl')
    assert len(deltas)==len(d01) and {d['id'] for d in deltas}==set(d01)
    for delta in deltas:
        i=delta['id']
        assert digest(first[i])==delta['before_sha256']
        assert digest(jsonpatch.apply_patch(first[i],delta['patch']))==delta['after_sha256']==digest(d01[i])
    serialized={}
    for t in TASKS:
        v=lines(root/'views/pending'/(t+'.jsonl'))
        serialized[t]={x['id']:x for x in v}
        assert len(v)==len(serialized[t])
        assert set(serialized[t])=={i for i,x in byid.items() if x[t] not in (NA,'WITHHELD')}
    for i,x in byid.items():
        for key in ['input','blueprint','plan','code','native','review','catalog','rights','source_file']:
            if x[key]:
                p=root/x[key]
                assert p.resolve().is_relative_to(root.resolve()) and p.exists(),(i,key)
        r=d01[i] if i in d01 else original[i]
        st=read(root/x['input'])
        gold=read(root/x['blueprint'])
        assert r['student']==st and r['gold']==gold and x['ready']==str(gold['ready'])
        assert r['source']==x['source'] and r['language']==x['language']
        for n,c in st['files'].items():assert (root/x['input']).with_suffix('').joinpath(n).read_bytes()==c.encode()
        assert x['input_text']=='\n\n'.join(t['role']+' — '+t['content'] for t in st['conversation'])
        files=r['files'] if i in d01 else r['reference_code']
        assert bool(x['code'])==bool(files)==bool(x['plan'])==gold['ready']
        if files:
            assert {p.name:p.read_bytes().decode() for p in (root/x['code']).iterdir()}==files
            assert read(root/x['plan'])==(r['plan'] if i in d01 else r['implementation_plan'])
        else:
            assert not (root/'code'/i).exists()
        case=read(root/x['review'])
        assert case['record_id']==i
        if i in d01:
            assert [c['check_id'] for c in case['checks']]==ROW_KEYS and case['record_sha256']==digest(r)
            assert x['review_status']==case['verdict']
            for task in TASKS:
                assert x[task]==case['task_availability'][task]['status']
            assert read(metadata/'final-double-check.json')['outcomes'][i]['decision_sha256']==digest(case)
            if files:
                proof=read(root/x['native'])
                assert proof['binding']==r['native'] and proof['log']==read(BASE/r['native']['evidence'])
            assert r['catalog']==read(root/x['catalog'])
        for t in TASKS:
            v=serialized[t].get(i)
            if i in d01:assert v==r['views'].get(t)
            if v is None:
                assert gold['intent']=='inspect' and t!=TASKS[0]
                continue
            assert v['input']==(dict(blueprint=gold,files=st['files']) if t==TASKS[2] else st)
            if t==TASKS[0]:assert v['target']==gold
            elif files:assert v['target']==dict(status='ready',files=files)
            else:assert v['target']==dict(status='needs_clarification',files={},questions=gold['questions'])
    return {t:len(v) for t,v in serialized.items()}

def seal(root):
    manifest={p.relative_to(root).as_posix():h(p) for p in sorted(root.rglob('*')) if p.is_file()}
    assert not any(p.endswith(('.zip','.pyc','.pem','.key','.tfstate')) or '.terraform/' in p for p in manifest)
    save(root/'metadata/content-manifest.json',manifest)
    pin=h(root/'metadata/content-manifest.json')
    check_manifest(root,'metadata/content-manifest.json',pin)
    manifest['metadata/content-manifest.json']=pin
    archive=root.with_suffix('.zip')
    with zipfile.ZipFile(archive,'x',compression=zipfile.ZIP_DEFLATED) as z:
        for p in manifest:z.write(root/p,p)
    with zipfile.ZipFile(archive) as z:
        assert z.namelist()==list(manifest)
        for p,d in manifest.items():assert sha(z.read(p))==d
    return dict(zip=str(archive),zip_sha256=h(archive),content_manifest_sha256=pin,files=len(manifest))

def finish(root,commit,allow_pending_final=False):
    a=export(root,commit,allow_pending_final)
    counts=verify(root)
    description=f"""# AWS blueprint expansion D01

Private review packet. **Zero accepted rows.** No frozen splits, formal benchmark, student inference or training. No cloud deployment or application execution.

The combined index contains 204 distinct candidates from 78 sources. It replaces 28 earlier intake-only versions by ID. The other 88 F01 cases remain in their original sealed scope. See history/F01 for all 116 original decisions. Earlier embedded review flags describe their own stage.

The D01 delta has 88 new IDs and 28 updated IDs. Its 74 ready records have 37 distinct Terraform projects. All 18 blocked records keep their questions with empty file maps. The 24 new inspections use real CloudFormation attachments and have no writer tasks. Across the combined inventory, 116 ready, 62 blocked and 26 inspection records produce {sum(counts.values())} serialized views. Views remain in views/pending. Only input files and designated view inputs are student-visible. The diagnostic pipeline requires an actual predicted blueprint and never substitutes gold.

D01 scope decisions are {dict(a['d01_tasks'])}. See review files, metadata/decisions, history snapshots, per-record repairs and the final double check. The 28 checks per record distinguish source and exclusion holds from available semantic decisions. The 40 gates in gates.csv cover D01. Historical F01 gates have not been overwritten. The catalog is a projection for inspection. Production capability is unverified. Prototype source audit flags describe the original fragments.

Final independent review is complete for {a['final_review_complete_ids']} of 116 D01 rows. The other {len(a['final_review_pending_ids'])} have explicit PENDING coverage, with no reviewer or review timestamp claimed. Earlier integrated decisions remain separate evidence. These pending placeholders are not semantic approvals.

No application code was supplied for either Lambda packaging case. The requested historical runtimes, input paths, handlers and externally owned assets remain explicit. Static proofs check configuration only. Empty remote organization, state bootstrap, AMI and runtime availability, external route tables, access policy and drift remain operational constraints. Binding hashes use sorted UTF-8 JSON without terminal LF. Raw proof bytes live under evidence or metadata/history. N01 documents the archive distribution. The revised Node plan has its own new check. Source fragments stay in provenance. Earlier evidence includes rejected attempts and superseded proposed plans.

Grant evidence matches 71 sources after R02. Seven sources remain explicitly ineligible for missing or mismatched evidence. No source has training clearance. Original notices, grants and citations are under evidence. See source-rights.csv. Duplicate screening left {a['duplicate_screen']['benchmark_unavailable']} unavailable benchmark shapes and {a['duplicate_screen']['external']} potential external matches. Resolve these, remaining exclusions including IaCGen, semantic and cross-format leads, preview exposure, project independence and category coverage before any split. The {a['provisional_groups']} provisional group holds are not audited independent groups.

The outstanding targets remain 1,000 accepted records, 50 audited independent groups and eight audited architecture categories. The controller handles any private publication and download verification. Keep sealed bytes unchanged when making separate publication CSV copies.
"""
    put(root/'README.md',description)
    put(root/'metadata/dataset-audit.md',description+'\n'+ '\n'.join('- **'+c['check_id']+' '+c['status']+'** '+c['reason'] for c in a['checks'])+'\n')
    return dict(**seal(root),views=counts,audit=a)

if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--allow-pending-final',action='store_true')
    args=parser.parse_args()
    assert __debug__
    commit=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()
    assert not subprocess.check_output(['git','status','--porcelain'])
    label='paired-d01-partial' if args.allow_pending_final else 'paired-d01'
    import tempfile
    assert not (OUT/label).exists() and not (OUT/(label+'.zip')).exists()
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        stage=Path(tmp)/label
        result=finish(stage,commit,args.allow_pending_final)
        stage.rename(OUT/label)
        archive=OUT/(label+'.zip')
        stage.with_suffix('.zip').rename(archive)
        result['zip']=str(archive)
    save(OUT/(label+'-result.json'),dict(result,source_commit=commit))
