"""Keep every triage lead and propagate holds by source. No split decisions."""
import subprocess
from collections import Counter
from expansion import WORK,OUT,lines,read,save
from d01_packet import put,table,seal,rights,verify_inputs
from d01_integrate import h

TRIAGE=WORK/'g02_triage/triage.json'
TRIAGE_PIN='16177f4651dd85630f8b259568fa3ee4ea7addb17f8f31edc8d43858d20a34f8'

def triage():
    assert h(TRIAGE)==TRIAGE_PIN
    report=read(TRIAGE)
    shapes=read(WORK/'shapes/audit.json')
    for new,old in [('external_holds','external_holds'),('internal_holds','internal_leads')]:
        for record,prior in zip(report[new],shapes[old],strict=True):
            assert record['review']=='PENDING' and all(record[k]==v for k,v in prior.items())
    pairs=report['external_holds']+report['additional_holds']
    assert len(set(tuple(p['pair']) for p in pairs))==len(pairs)==1336
    assert set(report['failures'])=={k for k,v in shapes['programs'].items() if 'error' in v}
    for e,v in report['failures'].items():
        assert {tuple(pair['pair']) for pair in v['all_local_lexical']}=={(i,e) for i in report['local_programs']}
    for r in pairs:
        a,b=r['pair']
        assert r['review']=='PENDING' and r['source']==shapes['programs'][a]['source']
        if r['comparison'] and r['comparison']['equal_normalized_document']:
            assert report['local_programs'][a]['normalized']==report['benchmark_index'][b]['normalized']
            assert report['sources'][r['source']]['disposition']=='exclude_template_and_descendants'
    assert len(report['sources'])==78
    return report

def hold(s,source_report,rights_record):
    return dict(source=s,disposition=source_report['disposition'],rights=rights_record['evidence'],
        eligible=False,split='pending',descendants='inherit hold',reason=source_report['observation'])

def export():
    report=triage()
    root=OUT/'g02-triage'
    seeds,_=verify_inputs()
    lic=rights(seeds)
    assert set(seeds)==set(report['sources'])
    put(root/'triage.json',TRIAGE.read_bytes())
    table(root/'source-dispositions.csv',[dict(**hold(s,v,lic[s]),external=v['leads'],additional=v['additional_leads'],internal=v['internal_count'],prior_group=v['prior_group']) for s,v in report['sources'].items()])
    table(root/'external-pairs.csv',[dict(source=v['source'],local=v['pair'][0],benchmark=v['pair'][1],review=v['review'],disposition=v['disposition'],signals=', '.join(v['reasons']),supplemental=extra) for extra,key in [(False,'external_holds'),(True,'additional_holds')] for v in report[key]])
    table(root/'parse-failures.csv',[dict(cell=k,reason=v['error'],diagnosis=v['diagnosis'],comparisons=len(v['all_local_lexical']),review=v['review']) for k,v in report['failures'].items()])
    for file in ['evidence.py','notes.py','report.py','verify.py']:
        put(root/'review-scripts'/file,(TRIAGE.parent/file).read_bytes())
    put(root/'README.md',"""# G02 exclusion triage

The full native-document comparison normalizes short CloudFormation tags and GetAtt notation. It identifies three template families matching nine benchmark cells despite different original serialization. Exclude those and two additional close template families, including their descendants. Quarantine two Terraform lineages with shared implementation and related requests. See the per-source dispositions and comparison evidence in triage.json.

The review retains 1,293 original pair leads, 43 additional leads and 822 internal leads. The twelve failed benchmark cells have lexical comparisons against every local program. No original raw or parsed hash matched. Boilerplate overlap is insufficient for attribution. Remaining semantic comparisons, IaCGen coverage, preview exposure and upstream eligibility stay open. All records remain outside training and formal evaluation. No split or independent group has been verified.

This report is a sidecar for paired-d01. New descendants inherit every parent hold and require their own review. Benchmark files remain excluded. The offline audit scripts refer to the VM evidence paths.
""")
    result=dict(**seal(root),counts=report['counts'],source_commit=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),accepted=0,training_ready=False)
    save(OUT/'g02-triage-result.json',result)
    print(result)

if __name__=='__main__':export()
