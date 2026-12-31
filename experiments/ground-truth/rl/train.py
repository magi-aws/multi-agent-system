"""Single-worker GRPO adapter. Importing this module never loads model libraries."""
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import unicodedata

from checklist import checklist
from ruler import memory, request, rows

SOURCE = Path.home()/'magi-data/out/v2/full/train.jsonl'
CONFIG = dict(output_dir='qwen-k1',num_generations=4,per_device_train_batch_size=4,
              max_completion_length=1024,learning_rate=1e-6,max_steps=100,bf16=True,
              report_to='none',push_to_hub=False)


def normalize(text):
    return re.sub(r'[^\w]+','',unicodedata.normalize('NFKC',text).casefold())


def structure(code):
    return tuple(sorted(re.findall(r'(?m)^\s*resource\s+"(aws_\w+)"',code)))


def prompts(records, benchmark, audit=False):
    texts = {normalize(request(x['prompt'])) for x in benchmark}
    shapes = {structure(x['reference_output']) for x in benchmark}
    kinds = {frozenset(x['resource'].split(', ')) for x in benchmark}
    for item in records:
        if item['split']!='train' or item.get('reserved',True) or item.get('not_for_training'):
            continue
        if not audit and not item.get('training_ready'):
            continue
        turns = item['conversation']
        if turns[0]['role']!='user' or sum(t['role']=='user' for t in turns)!=1:
            continue
        text = turns[0]['content']
        shape = structure(item['code'])
        if not shape or shape in shapes or frozenset(shape) in kinds:
            continue
        normalized = normalize(text)
        if not normalized or any(t in normalized or normalized in t for t in texts):
            continue
        facts = checklist(text)
        if not any(k.startswith('kind:') for k in facts):
            continue
        yield {'prompt':[{'role':'system','content':'Return AWS Terraform resource blocks only, raw HCL.'},
                         {'role':'user','content':text}]}


@lru_cache(maxsize=512)
def evaluate(text, code, timeout=180):
    memory()
    with subprocess.Popen([sys.executable,__file__,'worker'],stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,
                          start_new_session=True) as job:
        try:
            out,_ = job.communicate(json.dumps([text,code]),timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(job.pid,signal.SIGKILL)
            job.wait()
            raise TimeoutError
        if job.returncode:
            raise RuntimeError
        return float(out)


def rewards(prompts, completions, **kwargs):
    scores = []
    for prompt, completion in zip(prompts, completions, strict=True):
        try:
            scores.append(evaluate(prompt[-1]['content'],completion[-1]['content']))
        except (TimeoutError, RuntimeError, ValueError):
            scores.append(0.)
    return scores


def main():
    audit = sys.argv[1:]==['audit']
    with SOURCE.open() as stream:
        data = list(prompts(map(json.loads,stream),list(rows().values()),audit))
    print('eligible',len(data))
    if audit or not data:
        return
    if sys.argv[1:]!=['train']:
        return
    from datasets import Dataset
    from trl import GRPOConfig, GRPOTrainer
    from transformers import AutoModelForCausalLM
    model = AutoModelForCausalLM.from_pretrained(os.environ['QWEN_LOCAL'],local_files_only=True)
    GRPOTrainer(model=model,args=GRPOConfig(**CONFIG),train_dataset=Dataset.from_list(data),
                reward_funcs=rewards).train()


if __name__=='__main__':
    if sys.argv[1:]==['worker']:
        from scoring import gates, reward
        text, code = json.load(sys.stdin)
        print(reward(checklist(text),code,gates(code))['total'])
    else:
        main()
