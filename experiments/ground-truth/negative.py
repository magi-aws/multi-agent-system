"""Probe every policy, including those whose reference did not plan."""
from ruler import memory, rows, save, read
from scoring import truth


def probe(policy, resources):
    changes = [dict(**r, change=dict(actions=['create'], after={})) for r in resources]
    plan = dict(planned_values=dict(root_module=dict(resources=resources)),resource_changes=changes)
    memory()
    return truth(plan,policy)


if __name__=='__main__':
    done = read('negative.jsonl')
    unrelated = dict(address='aws_k1_dummy.x',type='aws_k1_dummy',name='x',values={})
    for key,row in rows().items():
        if key not in done:
            save('negative.jsonl',key,empty=probe(row['rego_policy'],[]),
                 unrelated=probe(row['rego_policy'],[unrelated]))
    for key,entry in read('negative.jsonl').items():
        if entry['empty'] is not False or entry['unrelated'] is not False:
            print(key,entry)
    print('tested',len(read('negative.jsonl')))
