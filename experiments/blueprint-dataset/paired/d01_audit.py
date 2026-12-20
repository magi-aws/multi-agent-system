"""Conservative duplicate leads. No independence inferred from distinct hashes."""
import csv
import re
import itertools
from collections import Counter
from expansion import bp,inputs,read,save,BANK,WORK,sha

def shingles(text,k):
    tokens=re.findall(r'[a-zA-Z0-9_]+',text.lower())
    return set(zip(*(tokens[i:] for i in range(k))))
def overlap(a,b):
    inter=len(a&b)
    return round(inter/max(1,len(a)+len(b)-inter),4)
def fields(resources):
    return tuple(sorted((r['type'],tuple(sorted(r['properties']))) for r in resources))
def signature(text,fmt,request):
    try: parsed=bp.code_fingerprint(text,fmt)
    except Exception:parsed=None
    try: shape=fields(bp.read_source(text,fmt)['resources'])
    except Exception:shape=None
    return dict(raw=sha(text.encode()),parsed=parsed,shape=shape,code=shingles(text,4),prompt=shingles(request,3))
def compare(a,b):
    return dict(raw=a['raw']==b['raw'],parsed=bool(a['parsed'] and a['parsed']==b['parsed']),
        shape=bool(a['shape'] and a['shape']==b['shape']),code=overlap(a['code'],b['code']),prompt=overlap(a['prompt'],b['prompt']))
def suspicious(m):
    return m['raw'] or m['parsed'] or m['shape'] or m['code']>=0.4 or m['prompt']>=0.45
def audit(seeds):
    registry=read(BANK/'collection-evidence/benchmark-exclusions.json')
    candidates={k:signature(next(iter(s['files'].values())),s['source_format'],(s.get('source_request') or {}).get('input','')) for k,s in seeds.items()}
    assert all(candidates[k]['parsed']==s['fingerprint'] for k,s in seeds.items())
    groups={k:k for k in seeds}
    leads=[]
    for a,b in itertools.combinations(seeds,2):
        x,y=seeds[a],seeds[b]
        m=compare(candidates[a],candidates[b])
        same_repo=x['provenance']['repo']==y['provenance']['repo']
        same_family=x['family']==y['family']
        if same_repo or same_family or suspicious(m):
            leads.append(dict(pair=[a,b],same_repo=same_repo,same_family=same_family,**m))
            left,right=sorted([groups[a],groups[b]])
            for k,v in groups.items():
                if v==right:groups[k]=left
    external=[]
    stats=Counter()
    for item in registry['datasets']:
        label=item['source']
        path=WORK/'rights'/(label+'.csv')
        assert sha(path.read_bytes())==item['sha256']
        with path.open(encoding='utf-8-sig',newline='') as f:
            for idx,r in enumerate(csv.DictReader(f),1):
                stats[label+'_rows']+=1
                for col in (['Reference output'] if label=='iac-eval' else ['initial','expected']):
                    code=r[col]
                    if not code.strip():continue
                    if code.startswith('```'):code='\n'.join(code.splitlines()[1:-1])
                    fmt='cloudformation' if r.get('type')=='cloudformation' else 'terraform'
                    other=signature(code,fmt,r.get('Prompt',r.get('utterance','')))
                    stats['programs']+=1
                    stats['parse_failures']+=int(other['parsed'] is None)
                    stats['shape_unavailable']+=int(other['shape'] is None)
                    for k,c in candidates.items():
                        m=compare(c,other)
                        if suspicious(m):
                            external.append(dict(source=k,benchmark=label,row=idx,column=col,format=fmt,**m))
        assert stats[label+'_rows']==item['records']
    return dict(algorithm='Union same repository, retained graph family, exact bytes/parsed program, equal multiset of canonical resource types with property names, code 4-gram Jaccard >=0.40 or request 3-gram >=0.45. All descendants inherit group. External hits are review holds.',
        exclusions=['IaCGen','IaC-Eval','Multi-IaC-Eval'],benchmarks=registry['datasets'],counts=dict(stats),bank_leads=leads,
        external_holds=external,provisional=groups,independent_groups=0,split=None,
        preview_hold=['bridge-v1:isolated_vpc','bridge-v1:private_versioned_bucket'],
        limitations='No IaCGen corpus comparison. Parsed and lexical comparisons cover original references. Review external leads, derivatives, template relationships, unsupported graphs and semantic equivalence before any split. Preview exposure stays out of untouched evaluation.')
if __name__=='__main__':
    report=audit(inputs()[0])
    save(WORK/'duplicates.json',report)
    print(report['counts'],len(report['external_holds']),len(set(report['provisional'].values())))
