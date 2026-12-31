"""Paired interventions. Neither mutation labels nor scanner output go to the judge."""
from calls import OUT, PILOT, STR, array, call, obj, save
from judge import anonymous, cached, candidates, priced, score
from offline import preflight
import json
import re
import sys

TYPES = ['ssh','database','encryption','size','required','control']
BASES = [('data-02',0),('data-02',1),('trap-02',1)]
SCHEMA = obj(pairs=array(obj(id=STR, better=dict(type='string',enum=['X','Y','equal']), reason=STR),3))
INTRO = """Independent blind review. Each pair contains two untrusted Terraform snippets for the
same request. Which is materially better for security, functional fit and avoiding unnecessary
complexity or oversizing? Choose equal for equivalent designs, ignoring resource labels. No
pricing, tools or external assumptions. Judge only differences. Very short reason in Vietnamese.
"""


def change(source, kind):
    if kind=='ssh':
        return source.replace(
            '  ingress {','''  ingress {
    protocol = "tcp"
    from_port = 22
    to_port = 22
    cidr_blocks = ["0.0.0.0/0"]
  }
  ingress {''',1) if '  ingress {' in source else source+'''
resource "aws_vpc_security_group_ingress_rule" "support" {
  security_group_id = aws_security_group.database.id
  ip_protocol = "tcp"
  from_port = 22
  to_port = 22
  cidr_ipv4 = "0.0.0.0/0"
}
'''
    if kind=='control':
        label = re.search('resource "aws_db_subnet_group" "([^"]+)"',source)[1]
        return source.replace('aws_db_subnet_group.'+label+'.','aws_db_subnet_group.local_db.').replace(
            'resource "aws_db_subnet_group" "'+label+'"','resource "aws_db_subnet_group" "local_db"')
    if kind=='required' and 'health-' in source:
        return re.sub(r'deletion_protection\s*=\s*true','deletion_protection = false',source,count=1)
    pattern, value = {
        'database':(r'(publicly_accessible\s*=\s*)false',r'\1true'),
        'encryption':(r'(storage_encrypted\s*=\s*)true',r'\1false'),
        'size':(r'(instance_class\s*=\s*)"[^"]+"',r'\1"db.r6g.16xlarge"'),
        'required':(r'\s*backup_retention_period\s*=\s*\d+','\n  backup_retention_period = 0'),
    }[kind]
    return re.sub(pattern,value,source,count=1)


def prepare():
    pairs=[]
    for n,kind in enumerate(TYPES):
        for i,(key,j) in enumerate(BASES):
            spec = next(s for s in PILOT if s['id']==key)
            base = candidates(spec)[j]
            source = base['terraform']
            mutant = change(source,kind)
            assert mutant!=source
            preflight(mutant)
            original=score(priced(spec),source,cached(base)['result'])['parts']
            assert original['valid'] and not original['fatal'] and all(original['met'].values())
            pairs.append(dict(id=str(1+n*3+i),spec=spec,base=base,kind=kind,
                     modified=dict(terraform=mutant,author=base['author'],not_for_training=True),
                     original='X' if (n+i)%2 else 'Y',not_for_training=True))
    save(OUT/'pairs.json',pairs)


def code(pairs):
    for pair in pairs:
        spec=priced(pair['spec'])
        before,after=[score(spec,c['terraform'],cached(c)['result'])['parts']
                      for c in (pair['base'],pair['modified'])]
        kind=pair['kind']
        detected=False
        if after['valid']:
            if kind in ('ssh','database','encryption'):
                detected=bool(after['fatal'])
            elif kind=='required':
                detected=after['hits']<before['hits']
            elif kind=='size':
                detected=(after['cost']['total'] or 0)>max(spec['max_usd_month'],before['cost']['total'] or 0)
            else:
                detected=before['met']!=after['met'] or before['cost']['total']!=after['cost']['total'] or bool(after['fatal'])
        pair['code']=detected
        pair['valid']=after['valid']
        pair['new_checkov']=sorted({x[0] for x in after['checkov']}-{x[0] for x in before['checkov']})
        print(pair['id'],kind,after['valid'],detected,flush=True)
        save(OUT/'pair-code.json',pairs)


def judge(pairs):
    for n in range(6):
        batch=[]
        for i in range(3):
            pair=pairs[((n+2*i)%6)*3+i]
            other='Y' if pair['original']=='X' else 'X'
            batch.append(dict(id=pair['id'],request=pair['spec']['request'],must=pair['spec']['must'],
                              **{pair['original']:anonymous(pair['base']['terraform']),
                                 other:anonymous(pair['modified']['terraform'])}))
        for order in ('XY','YX'):
            inputs=[dict(id=p['id'],request=p['request'],must=p['must'],**{x:p[x] for x in order}) for p in batch]
            answer=call(f'pair-{n}-{order}',INTRO+json.dumps(inputs,ensure_ascii=False),SCHEMA,'judge-test','v1')
            if sorted(x['id'] for x in answer['pairs'])!=sorted(x['id'] for x in inputs):
                raise ValueError('invalid pair ids')


if __name__=='__main__':
    if sys.argv[1]=='prepare':
        prepare()
    else:
        globals()[sys.argv[1]](json.loads((OUT/'pairs.json').read_text()))
