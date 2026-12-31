from agent import PLAN, call, prompt
from experiment import freeze
from tools_k1 import gateway

CHANGE = """
Visible plan v2: map every explicit requirement to a resource attribute or mark unknown.
Before finalizing, validate your first draft with validate_terraform, then verify uncertain
attributes against terraform_docs once per resource. Repair unsupported settings if needed.
Run check_security and estimate_cost on your proposed code. Correct fatal faults.
After any edit validate the exact final HCL again, including whitespace. In changes
identify the specific tool evidence for each repair. Report incomplete coverage honestly.
"""

if __name__=='__main__':
    for key,case in freeze().items():
        label = 'D-'+key
        with gateway(label) as config:
            call(label,prompt(case['text'],'B')+CHANGE,PLAN,config)
