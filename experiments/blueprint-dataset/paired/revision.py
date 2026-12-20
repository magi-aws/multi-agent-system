"""Apply externally authored JSON patches, seal exact payloads, join fresh reviews."""

import argparse
import csv
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from collections import Counter

import jsonpatch
import review_run as u
from review_run import (TASKS, bp, digest, dump, jsonl, read, require, rows, sha, table, tree, write)


def checkpoint(out,phase,**fields):
    p=out/'progress.json'
    state=read(p)
    state.update(phase=phase,**fields)
    state.setdefault('history',[]).append(dict(time=datetime.now(timezone.utc).isoformat(),phase=phase))
    tmp=out/'.new-progress.json'
    write(tmp,state)
    tmp.replace(p)


def commit():
    return subprocess.check_output(['git','rev-parse','HEAD'],cwd=u.REPO,text=True).strip()


def integrate(cfg,out,dest):
    for key,h in cfg['snapshots'].items():
        require(sha(out/f'snapshot-annotate_{key}/manifest.json')==h,key)
        require((out/f'review-shards/check_{key}.jsonl').is_file(),key)
    result=u.assemble(cfg,dest,commit())
    require(result['new']['preliminary_reviewed']==result['new']['rows'],'missing review')
    u.verify_export(dest)


def load_sealed(root):
    require(tree(root)=={**read(root/'manifest.json'),'manifest.json':sha(root/'manifest.json')},root)


def apply_instruction(record,alignment,instruction):
    before=dict(gold=record['gold'],plan=record['implementation_plan'],alignment=alignment)
    if instruction:
        require(instruction['before_sha256']==digest(dump(before)) and instruction['reason'],record['id'])
        after=jsonpatch.apply_patch(before,instruction['patch'])
        require(after!=before and after.keys()==before.keys(),'ineffective repair')
    else:
        after=before
    b,plan,a=after['gold'],after['plan'],after['alignment']
    student=record['student']
    bp.validate_blueprint(b,student['conversation'],student['files'])
    require(b['ready']==record['ready'] and a['id']==record['id'] and a['source']==record['source'],record['id'])
    if plan:
        require(plan['native']==before['plan']['native'] and plan['bindings']==a['bindings'],record['id'])
    require(bool(plan)==bool(record['reference_code']),record['id'])
    return b,plan,a


def groups(records,links):
    # Union only explicit equivalences and exact code duplicates. A common
    # resource type or a similar token set is only a manual-review signal.
    source_ids={r['source'] for r in records.values()}
    groups={s:s for s in source_ids}
    identical={}
    for r in records.values():
        if r['reference_code']:
            identical.setdefault(digest(dump(r['reference_code'])),set()).add(r['source'])
    for h,ids in identical.items():
        if len(ids)>1:
            links.append(dict(sources=sorted(ids),reason='Exact target project '+h))
    for link in links:
        old={groups[s] for s in link['sources']}
        require(link['reason'] and old,link)
        for s,g in groups.items():
            if g in old:
                groups[s]=min(old)
    return dict(rule='All descendants of a source stay together. Union exact target projects and documented project/template or architecture equivalents transitively. Resource type alone creates no link. Review graph, code and cross-format neighbors before any split.',
        links=links,groups={k:'candidate:'+g for k,g in sorted(groups.items())},status='PROVISIONAL',verified_independent_groups=0,
        assigned_splits=0,preview_exposed=u.CHECKLIST['preview_exposed_families'],exclusions=['IaCGen','IaC-Eval','Multi-IaC-Eval'])


def bind(root,record,line_hash):
    k=record['id']
    return dict(id=k,record_sha256=line_hash,revision=record['revision'],
      input_sha256=sha(root/record['input']),blueprint_sha256=sha(root/record['blueprint']),
      attachment_sha256=tree(root/'input'/k),reference_code_hashes=tree(root/'code'/k),
      plan_sha256=sha(root/record['plan']) if record['plan'] else None,
      alignment_sha256=record['alignment_sha256'],task_view_hashes=record['task_view_hashes'],
      original=tree(root/'provenance'/record['source']))


def revise(cfg,out,dest):
    prior=out/'first-review'
    load_sealed(prior)
    _,_,audit=u.inspect_pilot(cfg)
    require(read(prior/'metadata/native-audit.json')==audit,'native')
    data,lines=rows(prior/'metadata/records.jsonl')
    alignments,_=rows(prior/'metadata/source-alignment.jsonl')
    reviews,_=rows(prior/'metadata/case-review.jsonl','record_id')
    changes,_=rows(out/'repair-instructions.jsonl')
    required={k for k,v in reviews.items() if v.get('preliminary_review',v)['issues']}
    require(required<=changes.keys()<=data.keys(),sorted(required-changes.keys()))
    groups_report=groups(data,read(out/'group-links.json'))
    proof_keys={k:h for h,entry in audit['bindings'].items() for k in entry['records']}
    meta=dest/'metadata'
    for name in read(prior/'manifest.json'):
        if name.startswith(('input/','code/','provenance/','metadata/native/','metadata/initial-native/','metadata/shards/','quarantine/')) or name in ['source-references.csv','coverage.csv','metadata/native-audit.json','metadata/checklist.json','metadata/schema.json','metadata/source-similarity.json','metadata/source-context-audit.json','metadata/pilot-handoff.json','metadata/pilot-records.jsonl','metadata/pilot-source-alignment.jsonl']:
            write(dest/name,(prior/name).read_bytes())
    for name in ['records.jsonl','source-alignment.jsonl','case-review.jsonl','dataset-audit.json','repair-list.jsonl','construction-recheck-manifest.json']:
        write(meta/'first-review'/name,(prior/'metadata'/name).read_bytes())
    write(meta/'split-audit.json',groups_report)
    write(meta/'repair-instructions.jsonl',(out/'repair-instructions.jsonl').read_bytes())
    views={t:[] for t in TASKS}
    summary=[]
    ledger=[]
    for k,r in data.items():
        before=bind(prior,r,lines[k])
        b,plan,a=apply_instruction(r,alignments[k],changes.get(k))
        alignments[k]=a
        write(dest/r['blueprint'],dump(b)+'\n')
        if plan:
            write(dest/r['plan'],dump(plan)+'\n')
            proof=audit['bindings'][proof_keys[k]]
            require(proof['project']==tree(dest/'code'/k) and proof['proof']==plan['native'],k)
        tasks=r['task_view_hashes']
        r.update(gold=b,implementation_plan=plan,catalog={f:b[f] for f in r['catalog']},
            revision=cfg['revision'],split_group=groups_report['groups'][r['source']],
            review_status='PENDING_REVIEW',alignment_sha256=digest(dump(a)),task_view_hashes={},
            native_binding=proof_keys.get(k),first_review_sha256=r.pop('review_sha256'))
        for task in tasks:
            view=dict(id=k,input=r['student'] if task!=TASKS[2] else dict(blueprint=b,files=r['student']['files']))
            if task==TASKS[0]:
                view['target']=b
            elif r['reference_code']:
                view['target']=dict(status='ready',files=r['reference_code'])
            else:
                view['target']=dict(status='needs_clarification',files={},questions=b['questions'])
            u.validate_view(r,task,view)
            views[task].append(view)
            r['task_view_hashes'][task]=digest(dump(view))
        after=bind(dest,r,digest(dump(r)))
        for field in ['input_sha256','attachment_sha256','reference_code_hashes','original']:
            require(before[field]==after[field],(k,field))
        ledger.append(dict(id=k,before=before,after=after,
          disposition='APPLIED' if k in changes else 'PAYLOAD_UNCHANGED',
          reasons=changes.get(k,{}).get('reason',[]),prior_issues=reviews[k].get('preliminary_review',reviews[k])['issues']))
        if k not in changes:
            require(all(before[f]==v for f,v in after.items() if f not in ('revision','record_sha256')),k)
        summary.append(dict(id=k,intent=b['intent'],region=b['region'] or '',types=r['resource'],resources=len(b['resources']),
            observed=len(b['observed_resources']),constraints=', '.join(b['constraints']),questions=len(b['questions']),
            conflicts=len(b['conflicts']),proposals=len(b['proposals']),evidence=len(b['evidence']),ready=b['ready'],blueprint=r['blueprint']))
    table(dest/'blueprint_summary.csv',summary)
    jsonl(meta/'records.jsonl',data.values())
    jsonl(meta/'source-alignment.jsonl',alignments.values())
    jsonl(meta/'repair-ledger.jsonl',ledger)
    for t in TASKS:
        jsonl(dest/f'views/pending/{t}.jsonl',views[t])
        for split in ['train','validation','test']:
            write(dest/f'views/{split}/{t}.jsonl','')
    assignments={name:cfg['assignments']['review_'+letter] for name,letter in [('final_a','a'),('final_b','b')]}
    assignments['final_new']=sorted(set(data)-set(assignments['final_a'])-set(assignments['final_b']))
    write(meta/'assignments.json',assignments)
    verify_bound(dest)


def verify_bound(root):
    m=root/'metadata'
    records,hashes=rows(m/'records.jsonl')
    ledger,_=rows(m/'repair-ledger.jsonl')
    _,ah=rows(m/'source-alignment.jsonl')
    require(set(ledger)==set(records)==set(ah),'ledger coverage')
    for k,r in records.items():
        require(ledger[k]['after']==bind(root,r,hashes[k]),k)
        require(read(root/r['input'])==r['student'] and read(root/r['blueprint'])==r['gold'] and ah[k]==r['alignment_sha256'],k)
        if r['plan']:
            require(read(root/r['plan'])==r['implementation_plan'],k)
    for t in TASKS:
        data,h=rows(root/f'views/pending/{t}.jsonl')
        require(h=={k:r['task_view_hashes'][t] for k,r in records.items() if t in r['task_view_hashes']},t)
        for k,v in data.items():
            u.validate_view(records[k],t,v)
    return records
