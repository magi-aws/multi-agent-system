#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
python_bin="${IAC_TEST_PYTHON:-$PWD/.venv/bin/python}"
export PYTHON_DOTENV_DISABLED=1 IAC_DEPLOYMENT_ENABLED=0 IAC_TRACE_PROVIDER=disabled
export IAC_LLM_PROVIDER=fixture IAC_COST_PROVIDER=disabled
"$python_bin" -c 'import boto3, interegular, yaml'
"$python_bin" -m unittest discover -s tests
"$python_bin" -m iac_agent.evaluation --cases eval/system-1000.json --summary-only |
  "$python_bin" -c '
import json, sys
result = json.load(sys.stdin)
print(json.dumps(result, indent=2))
if result["provider"] != "fixture" or result["validation_profile"] != "catalog" or result["behavior_passed"] != result["total"] or result["total"] < 1000:
    sys.exit("Agent regression suite failed")
'
