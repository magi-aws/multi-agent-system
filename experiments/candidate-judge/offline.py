"""Linux runner. AWS provider RPC uses local Unix sockets only."""
import ctypes as C
import errno
import hashlib
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

import hcl2
from iac_agent.hcl import PARSE_OPTIONS
from iac_agent.terraform import PROVIDER_VERSION

PROVIDER = '''terraform {
  required_version = "= 1.13.5"
  required_providers {
    aws = {
      source = "hashicorp/aws"
      version = "= 6.36.0"
    }
  }
}
provider "aws" {
  region                      = "ap-southeast-1"
  skip_credentials_validation = true
  max_retries                 = 0
  skip_metadata_api_check     = true
  skip_region_validation      = true
  skip_requesting_account_id  = true
}
'''


def offline():
    # Fail closed even for tools with implicit update checks.
    lib = C.CDLL('libseccomp.so.2')
    lib.seccomp_init.restype = C.c_void_p
    ctx = C.c_void_p(lib.seccomp_init(0x7fff0000))
    class Compare(C.Structure):
        _fields_ = [('arg', C.c_uint), ('op', C.c_int), ('a', C.c_uint64), ('b', C.c_uint64)]
    # SCMP_CMP_NE, AF_UNIX
    if not ctx or lib.seccomp_rule_add_array(ctx, 0x50000 | errno.EPERM,
            lib.seccomp_syscall_resolve_name(b'socket'), 1, C.byref(Compare(0,1,1,0))) or lib.seccomp_load(ctx):
        raise RuntimeError('network isolation unavailable')


def run(folder, log, *args, stdin=None):
    start = time.monotonic()
    env = dict(HOME=str(folder), PATH=os.environ['PATH'], PYTHONDONTWRITEBYTECODE='1',
               AWS_EC2_METADATA_DISABLED='true', AWS_ACCESS_KEY_ID='offline', AWS_SECRET_ACCESS_KEY='offline',
               CHECKPOINT_DISABLE='1', TF_IN_AUTOMATION='1', LOG_LEVEL='ERROR', GOMAXPROCS='2')
    try:
        proc = subprocess.run(args, cwd=folder, env=env, text=True, input=stdin,
                              capture_output=True, timeout=45, preexec_fn=offline)
    except subprocess.TimeoutExpired:
        proc = subprocess.CompletedProcess(args, 124, '', 'timeout')
    log.append(dict(args=args, seconds=round(time.monotonic()-start,3), status=proc.returncode,
                    parent='gates', retry=0, tokens=0, version='offline-v1'))
    return proc


def fields(value):
    if isinstance(value, dict):
        for key, child in value.items():
            yield key, child
            yield from fields(child)
    if isinstance(value, list):
        for child in value:
            yield from fields(child)


def preflight(source):
    if not source.strip() or len(source)>65000:
        raise ValueError('empty or oversized')
    if re.search(r'(?i)checkov\s*:\s*skip|\b(?:templatefile|file\w*|pathexpand|abspath|provider::\w+)\s*\(', source):
        raise ValueError('skip or file access')
    doc = hcl2.loads(source, serialization_options=PARSE_OPTIONS)
    if set(doc)-{'resource','locals','variable','output','terraform','provider'}:
        raise ValueError('data/module or unsupported top-level block')
    if any(k in {'provisioner','connection','dynamic','backend','cloud','for_each','action_trigger'}
           for k,_ in fields(doc)):
        raise ValueError('execution or unsupported expansion')
    if 'terraform' in doc or 'provider' in doc:
        from iac_agent.hcl import load_hcl
        from iac_agent.terraform import TERRAFORM_SETTINGS
        full = load_hcl(source)
        if full['terraform'] != TERRAFORM_SETTINGS or full['provider'] != {'aws':{'region':'ap-southeast-1'}}:
            raise ValueError('untrusted provider configuration')
    resources = {}
    for group in doc.get('resource', []):
        for kind, items in group.items():
            if not re.fullmatch('aws_[a-z0-9_]+',kind):
                raise ValueError('non-AWS resource')
            for name, body in items.items():
                addr = kind+'.'+name
                if 'count' in body:
                    raise ValueError('unsupported resource count')
                if addr in resources:
                    raise ValueError('duplicate')
                resources[addr] = body
    if not resources or len(resources)>100 or not any(set(b)-{'__is_block__','tags','name'} for b in resources.values()):
        raise ValueError('no substantive infrastructure')
    return resources


@lru_cache
def verify(binary, mtime):
    with binary.open('rb') as stream:
        if hashlib.file_digest(stream,'sha256').hexdigest() != '6d6a1e9d5392bca741afea107fb4dfc7043a8f433ad7bb9f6822dde1cbeec031':
            raise ValueError('wrong AWS plugin checksum')


def inspect(source, commands, policy=None):
    resources = preflight(source)
    with tempfile.TemporaryDirectory() as d:
        folder = Path(d)
        (folder/'main.tf').write_text(source)
        if 'terraform' not in hcl2.loads(source):
            (folder/'versions.tf').write_text(PROVIDER)
        shutil.copyfile(os.environ['IAC_PROVIDER_LOCKFILE'],folder/'.terraform.lock.hcl')
        mirror = Path(__file__).resolve().parents[3]/'.provider'
        plugin = mirror/f'registry.terraform.io/hashicorp/aws/{PROVIDER_VERSION}/linux_amd64'
        if not plugin.is_dir():
            raise ValueError('missing pinned provider')
        binary = plugin/'terraform-provider-aws_v6.36.0_x5'
        verify(binary, binary.stat().st_mtime_ns)
        # Pin the unpacked binary once per process instead of hashing 839 MB on each RPC.
        (folder/'.terraformrc').write_text('provider_installation {\n  dev_overrides {\n    "hashicorp/aws" = "'+str(plugin)+'"\n  }\n}\n')
        (folder/'.terraform').mkdir()
        (folder/'.terraform/providers').symlink_to(mirror)
        def tf(*args):
            return run(folder,commands,'terraform',*args)
        for stage in [('fmt','main.tf'), ('validate','-json')]:
            proc = tf(*stage)
            if proc.returncode:
                errors = [x['summary'] for x in json.loads(proc.stdout or '{}').get('diagnostics',[])]
                raise ValueError(stage[0]+' failed '+str(errors[:3]))
        plan = tf('plan','-refresh=false','-input=false','-lock=false','-out=plan','-no-color')
        if policy:
            if plan.returncode:
                return False
            (folder/'policy.rego').write_text(policy)
            result = run(folder,commands,'opa','eval','--format=raw','--stdin-input','-d','policy.rego',
                         'data.terraform.policy.main',stdin=tf('show','-json','plan').stdout)
            return result.returncode == 0 and result.stdout.strip()=='true'
        scan = run(folder, commands, 'checkov','--framework','terraform','--file','main.tf',
                   '--skip-download','--quiet','--output','json')
        if scan.returncode not in (0,1) or not scan.stdout.strip():
            raise ValueError('Checkov failed')
        parsed = json.loads(scan.stdout)
        if isinstance(parsed,dict) and parsed.get("resource_count")==0 and not parsed.get("parsing_errors"):
            raise ValueError("Checkov no coverage")
        if not isinstance(parsed,dict) or parsed['summary']['parsing_errors'] or parsed['summary']['skipped']:
            raise ValueError('Checkov incomplete')
        issues = sorted([c['check_id'],c['resource'],c['check_name']] for c in parsed['results']['failed_checks'])
        return resources, issues, 'planned' if not plan.returncode else 'not planned'
