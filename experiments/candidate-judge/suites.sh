#!/usr/bin/env bash
# Run from this directory after sourcing ~/magi-dev/env.sh.
set -eu
export PYTHONDONTWRITEBYTECODE=1 PYTHON_DOTENV_DISABLED=1 IAC_DEPLOYMENT_ENABLED=0 IAC_TRACE_PROVIDER=disabled
export IAC_LLM_PROVIDER=fixture IAC_INTAKE_LLM_PROVIDER=fixture IAC_COST_PROVIDER=disabled
export IAC_TEST_ENGINE_MODE=http IAC_TEST_AWS_DOCS=0 IAC_TEST_VALIDATION=catalog
out=$PWD/../../../evidence/J1
cd ../../../app
if [[ $1 == frontend ]]; then
  cd frontend
  exec node --test --test-concurrency=1 tests/*.test.mjs >"$out/frontend.log" 2>&1
fi
exec >"$out/backend.log" 2>&1
export PATH="${J1_PG_BIN:-/tmp/j1pg/bin}:$PATH"
postgres --version
base=$(mktemp -d /tmp/magi-j1-XXXXXXXX)
cleanup() {
  for name in db restore; do
    if [[ -f $base/$name/postmaster.pid ]]; then
      pg_ctl -D "$base/$name" -m fast -w stop || return 1
    fi
  done
  rm -rf -- "$base"
}
trap cleanup EXIT
for name in db restore; do
  initdb -D "$base/$name" -U postgres --auth-local=trust --auth-host=reject --encoding=UTF8 --locale=C
  pg_ctl -D "$base/$name" -l "$base/$name.log" -o "-k $base/$name -c listen_addresses=''" -w start
done
export IAC_TEST_POSTGRES_URL="postgresql://postgres@/postgres?host=$base/db"
export IAC_TEST_RESTORE_URL="postgresql://postgres@/postgres?host=$base/restore"
"$IAC_TEST_PYTHON" -m unittest discover -s backend/tests
