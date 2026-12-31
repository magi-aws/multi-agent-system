#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
python_bin=${IAC_TEST_PYTHON:-$PWD/.venv/bin/python}
"$python_bin" -m pip install -e '.[sagemaker,postgres]' -r requirements-eval.txt -r requirements-costs.txt \
  -r requirements-mcp.txt -r requirements-langgraph.txt -r requirements-langfuse.txt \
  -r experiments/kaggle-local-model/requirements-test.txt
"$python_bin" -m pip check
