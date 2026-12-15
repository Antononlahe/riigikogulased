#!/usr/bin/env bash
set -euo pipefail
: "${DATABASE_URL:?No database configured}"
export PGCONNECT_TIMEOUT=20
# Never send connection diagnostics or row values to public Actions logs.
log=$(mktemp)
trap 'rm -f -- "$log"' EXIT
if ! (cd apps/scraper && uv run --frozen parteidistsipliin-scraper prepare-release) > "$log" 2>&1; then
  echo "::error::Migration or archive recovery failed. Release held."
  grep -Eo '(IntegrityError|[A-Za-z]+Violation|[A-Za-z]+Error|LockNotAvailable|QueryCanceled):' "$log" | tail -3 || true
  exit 1
fi
grep -E '^(Applied migrations|Recovered [0-9]+ missing votes|\{"active_members":)' "$log" || true
if ! psql "$DATABASE_URL" -X -q -v ON_ERROR_STOP=1 -f packages/db/release-check.sql 2>"$log"; then
  grep -oE 'HOLD - [^.]+' "$log" || true
  echo "::error::Schema or data checks failed. Release held."
  exit 1
fi
