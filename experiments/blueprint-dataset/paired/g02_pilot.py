"""Seal a disjoint, source-held conversation pilot. Never infer readiness from a lint result."""
import csv
import jsonpatch
from pathlib import Path
from collections import Counter
import sys
from expansion import WORK, OUT, TASKS, bp, lines,read,save,views,seal_shard,checked_delta,scoped_change
from d01_integrate import h,digest,verify_inputs,decisions
from d01_review import load
from d01_packet import put,rights
from g02_holds import triage
from g02_batch import native
from g02_export import proof_check

PILOT=WORK/'g02_pilot'
NAMES=('dialog','positive')

def check_conversation(row):
    g=row['gold']
    conv=row['student']['conversation']
    assert all(t['source_id']==f'turn:{idx}' for idx,t in enumerate(conv))
    assert conv[0]['role']=='user'
    assert views(row).keys()==set(TASKS)
    if g['proposals']:
        assert any(t['role']=='assistant' for t in conv)
        for proposal in g['proposals']:
            assert bp.pointer_get(g,proposal['path'])!=proposal['value']
    for item in g['conflicts']:
        assert len(set(map(digest,item['values'])))>=2
        assert len(item['evidence'])>=len(item['values'])
        assert all(ev['path']==item['path'] for ev in item['evidence'])
        assert any(q['blocking'] and q['path']==item['path'] for q in g['questions'])
    if row['files']:
        assert g['ready'] and row['plan'] and g['output_format']=='cloudformation'
        if row['student']['files']:
            assert g['intent']=='modify'
            patch=row['alignment']['patch']
            assert jsonpatch.apply_patch(row['student']['files'],patch)==row['files']
            assert row['student']['files'].keys()==row['files'].keys()
            old,new=(bp.read_source(next(iter(d.values())),'cloudformation')['parsed'] for d in (row['student']['files'],row['files']))
            delta=scoped_change(old,new,row["alignment"]["allowed_scope"])
            assert delta and all(op['path'].startswith('/Resources/') for op in delta)
            return delta
    else:assert not g['ready'] and any(q['blocking'] for q in g['questions'])
    return []

def prepare(name):
    assert name in NAMES
    assignments=read(PILOT/'assignments.json')
    assert len(set(assignments['dialog']+assignments['positive']))==16
    with (OUT/'paired-d01/index.csv').open(encoding='utf-8-sig') as f:
        index={d['id']:d for d in csv.DictReader(f)}
    seeds,_=verify_inputs()
    held=triage()['sources']
    grants=rights(seeds)
    rows=lines(PILOT/name/'rows.jsonl')
    assert Counter((r['source'],r['language']) for r in rows)==Counter((s,l) for s in assignments[name] for l in ['en','vi'])
    for row in rows:
        s=row['source']
        parent=index[row['parent_id']]
        assert parent['source']==s and parent['language']==row['language'] and row['id'] not in index
        assert held[s]['disposition']=='hold_incomplete_screen' and grants[s]['grant_matched']
        assert bool(row['files'])==(name=='positive')
        assert row['revision']==1 and row['origin'] not in ['original_pair','translation']
        row.update(source_sha256=digest(seeds[s]),parent_input_sha256=h(OUT/'paired-d01'/parent['input']),parent_gold_sha256=h(OUT/'paired-d01'/parent['blueprint']))
        row['parsed_edit_delta']=check_conversation(row)
    return rows

def first(name):
    rows=prepare(name)
    if any(r['files'] for r in rows):native(rows,'g02_first',name)
    seal_shard(name,rows,verify_inputs()[0],'g02_first')

def final(name,pin,repair=None):
    rows=load('g02_first',name,pin)
    v=decisions('g02_first',name,pin)
    fixes=read(Path(repair)) if repair else {}
    for row in rows:
        i=row['id']
        if i in fixes:
            patch=fixes[i]['patch']
            assert all(op['path'].startswith(('/gold/','/alignment/','/student/','/plan/','/files/')) for op in patch)
            jsonpatch.apply_patch(row,patch,in_place=True)
            row.update(revision=2,revision_reason=fixes[i]['reason'])
            row['parsed_edit_delta']=check_conversation(row)
        else:assert v[i]['verdict']=='PASS'
    if any(r['files'] for r in rows):
        # Reuse exclusively when project and both complete contexts are unchanged.
        proof_check('g02_first',name,load('g02_first',name,pin))
        root=WORK/'g02_first'/(name+'-proofs')
        target=WORK/'g02_final'/(name+'-proofs')
        changed={r['source'] for r in rows if r['id'] in fixes and any(op['path'].split('/')[1] in ('files','plan','student','gold') for op in fixes[r['id']]['patch'])}
        if changed:native([r for r in rows if r['source'] in changed],'g02_final',name)
        for path in root.glob('*.json'):
            if path.stem not in changed and (not changed or path.name!='profile.json'):
                put(target/path.name,path.read_bytes())
        proof_check('g02_final',name,rows)
    seal_shard(name,rows,verify_inputs()[0],'g02_final')

if __name__=='__main__':
    assert __debug__
    {'first':first,'final':final}[sys.argv[1]](*sys.argv[2:])
