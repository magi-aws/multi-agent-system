"""Isolated static proof runner for hand-audited D01 single-file proposals only."""
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
import native_safe as native
from expansion import TF_HASHES, WORK, encode, sha, save, bp

ARCHIVE='terraform-provider-archive_v2.7.1_x5'
MIRROR=Path('/tmp/magi-archive-271-profile-20261220/mirror')
PINS={**TF_HASHES,ARCHIVE:'78b1c8b92b533a3d188b7cbc7f4ef8f0d24f1973561e92aa9d7f8af39c13e050'}

def approve(text):
    obj=bp.read_hcl(text)
    if set(obj)-{'terraform','variable','provider','resource','data','locals','output'}:raise ValueError('Unsupported top-level block')
    if re.search(r'\b(provisioner|connection|(?<!path\.)module|external|local-exec|remote-exec)\b',text):raise ValueError('Execution or external context')
    if re.search(r'\b(file|filebase64|templatefile|pathexpand|fileset)\s*\(',text):raise ValueError('Local evaluation')
    assert len(obj['terraform'])==1
    required=obj['terraform'][0]['required_providers'][0]
    expected={'aws':{'source':'hashicorp/aws','version':'= 6.36.0'}}
    if 'archive' in required:expected['archive']={'source':'hashicorp/archive','version':'= 2.7.1'}
    assert required==expected
    for block in obj.get('provider',[]):assert set(block)=={'aws'}
    for typ in ('resource','data'):
        for block in obj.get(typ,[]):
            for label in block:
                assert label.startswith('aws_') or (label=='archive_file' and 'archive' in required and typ=='data')
    return 'archive' in required

def validate(source,text,output):
    archive=approve(text)
    native.MIRROR=MIRROR if archive else Path('/tmp/mirror')
    pins=PINS if archive else TF_HASHES
    paths=[native.BIN/'terraform',*(p for p in native.MIRROR.rglob('*') if p.is_file())]
    assert len(paths)==len(pins) and {p.name:native.filehash(p) for p in paths}==pins
    code=native.fmt(text)
    assert approve(code)==archive
    proof=native.check('main.tf',code)
    proof.update(profile='magi.native.d01.static.3',source=source,tool_hashes=pins,
        script_sha256=native.filehash(Path(__file__)),runner_sha256=native.filehash(Path(native.__file__)),
        checked=datetime.now(timezone.utc).isoformat())
    save(output/(source+'.json'),proof)
    with (output/(source+'.tf')).open('xb') as f:f.write(code.encode())
    print(source,proof['status'],proof['commands'][-1]['output'][-500:] if proof['status']!='PASS' else '',flush=True)

if __name__=='__main__':
    assert __debug__
    root=WORK/'supplement'
    raw=(root/sys.argv[1]).read_bytes()
    assert sha(raw)==sys.argv[2]
    for key,value in json.loads(raw).items():
        assert re.fullmatch('tf-[a-f0-9]{16}',key)
        validate(key,value['code'],root/sys.argv[3])
