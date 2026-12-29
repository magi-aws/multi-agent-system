"""Single turn, no invented clarification answers or provider calls."""
from collections import Counter
import random
import re

from iac_agent.workflow import Workflow, AgentError
from ruler import evaluate, read, request, save, usable

SUPPORTED = set("""aws_vpc aws_route_table aws_subnet aws_route_table_association
aws_security_group aws_instance aws_s3_bucket aws_s3_bucket_public_access_block
aws_s3_bucket_server_side_encryption_configuration aws_s3_bucket_versioning""".split())


def missing(row):
    kinds = set(row['resource'].split(', ')) - SUPPORTED
    return sorted({'rds' if kind.startswith('aws_db_') else re.sub('^aws_', '', kind).split('_')[0]
                   for kind in kinds})


def run(row):
    steps = []
    result = dict(author='engine', steps=steps, missing=missing(row))
    try:
        state = Workflow(intake_mode='legacy').run(request(row['prompt']), [],
                                               lambda stage, *_: steps.append(stage))
        if state['status'] == 'WAITING_FOR_INPUT':
            return dict(result, outcome='asked', questions=state['questions'])
        code = state['files']['main.tf']
        gate = evaluate(code, row['rego_policy'])
        return dict(result, outcome='correct' if gate['reason']=='pass' else 'wrong',
                    terraform=code, gate=gate)
    except AgentError as exc:
        unsupported = exc.code == 'UNSUPPORTED_REQUIREMENT' and result['missing']
        return dict(result, outcome='unsupported' if unsupported else 'failed', error=exc.code)
    except Exception as exc:
        return dict(result, outcome='failed', error=type(exc).__name__)


def split(tasks):
    rng = random.Random(1701)
    pool = sorted(tasks)
    rng.shuffle(pool)
    pool.sort(key=lambda k:int(tasks[k]['difficulty']))
    # Ten disjoint difficulty quantiles, one draw per split in each.
    pairs = [rng.sample(pool[i*len(pool)//10:(i+1)*len(pool)//10],2) for i in range(10)]
    return {label:[p[j] for p in pairs] for j,label in enumerate(('tune','hold'))}


if __name__=='__main__':
    tasks = usable()
    done = read('engine.jsonl')
    for key, row in tasks.items():
        if key not in done:
            save('engine.jsonl',key,**run(row))
    print(Counter(x['outcome'] for x in read('engine.jsonl').values()))
    print(split(tasks))
