"""Anonymous, bounded evidence collection for the pinned source bank. No remote code execution."""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import quote

BANK = Path('/home/ubuntu/magi-dataset-input/source-bank')
PIN='e791a9d6d338c2e7eceadad2d2cc9ea4ad6881a63425dc28c200e343f951e3f8'

def sha(data):
    return hashlib.sha256(data).hexdigest()

def get(url, limit=2000000):
    res=subprocess.run(['curl','-q','--proto','=https','-L','--max-redirs','4','--max-time','25','--max-filesize',str(limit),'-s','-w','%{http_code}',url],capture_output=True)
    return res.stdout[:-3], (str(res.returncode)+'/'+res.stdout[-3:].decode(errors='replace'))

def collect(seed):
    p=seed['provenance']
    repo=p['repo']
    assert re.fullmatch('[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+',repo)
    dest=root/seed['id']
    dest.mkdir()
    info={'id':seed['id'],'repo':repo,'declared':p['declared_code_license'],'historical_upstream_commit':p['upstream_commit'],'eligibility':'PENDING','requests':{},'retained':{}}
    def fetch(url):
        data,status=get(url)
        info['requests'][url]=status
        return data if status=='0/200' else b''
    refs=fetch('https://github.com/'+repo+'.git/info/refs?service=git-upload-pack')
    head=re.search(rb'([0-9a-f]{40}) HEAD\x00',refs)
    if head:
        commit=head[1].decode()
        info['observed_commit']=commit
        base='https://raw.githubusercontent.com/'+repo+'/'+commit+'/'
        data=fetch(base+quote(p['file_path']))
        info['observed_file_sha256']=sha(data) if data else None
        info['same_bytes']=data==seed['files']['main.tf'].encode()
        for names in (['LICENSE','LICENSE.md','LICENSE.txt','COPYING'],['NOTICE','NOTICE.txt','NOTICE.md']):
            for name in names:
                body=fetch(base+name)
                if body and b'\0' not in body and len(body)<150000 and b'<html' not in body.lower():
                    (dest/name).write_bytes(body)
                    info['retained'][name]=sha(body)
                    break
    info['scope']='Root files at observed revision only. Original upstream commit unknown. Verify subdirectory terms, attribution, notices and permission before acceptance.'
    (dest/'check.json').write_text(json.dumps(info,indent=2))
    print(seed['id'],info.get('same_bytes'),list(info['retained']),flush=True)

if __name__=='__main__':
    root=Path(sys.argv[1])
    root.mkdir()
    manifest=(BANK/'content-manifest.json').read_bytes()
    assert sha(manifest)==PIN
    for file in ['seeds.jsonl','collection-evidence/benchmark-exclusions.json']:
        assert sha((BANK/file).read_bytes())==json.loads(manifest)[file]
    seeds=list(map(json.loads,(BANK/'seeds.jsonl').open()))
    for d in json.loads((BANK/'collection-evidence/benchmark-exclusions.json').read_bytes())['datasets']:
        assert d['url'].startswith('https://huggingface.co/datasets/')
        data,status=get(d['url'],50000000)
        print(d['source'],status,sha(data)==d['sha256'],flush=True)
        if sha(data)==d['sha256']:
            (root/(d['source']+'.csv')).write_bytes(data)
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        list(pool.map(collect,[x for x in seeds if x['source_format']=='terraform']))
