#!/bin/bash
set -eu
. ~/magi-dev/env.sh
cd ~/magi-dev/multi-agent-system/experiments/ground-truth
export PATH="$HOME/magi-dev/.tmp-tools/j1-tools/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHON_DOTENV_DISABLED=1
export CODEX_HOME="${CODEX_HOME:-$HOME/.codex}"
export PYTHONPATH="$PWD:$PWD/../candidate-judge:$PWD/../.."
export TMPDIR="$HOME/magi-dev/.tmp-tools"
exec "$IAC_TEST_PYTHON" "$@"
