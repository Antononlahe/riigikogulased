#!/usr/bin/env bash
# The only persistent file from a release rehearsal is the encrypted backup.
set -euo pipefail
umask 077
: "${PG_CONTAINER:?Missing isolated PostgreSQL 18 service}"
: "${DATABASE_URL:?Missing source database}"
: "${RUNNER_TEMP:?Missing temporary directory}"
work=$(mktemp -d "$RUNNER_TEMP/release.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
# Keep the runner's private connection separate from the restore destination.
bash scripts/runner/pg-dump.sh > "$work/pre-release.dump" 2>"$work/backup.log" || {
  echo "::error::Database export failed. Check connectivity, database role and locks."
  exit 1
}
test -s "$work/pre-release.dump"
scripts/seal-backup.sh dump-file "$RUNNER_TEMP/sealed" "$work/pre-release.dump"
(cd "$RUNNER_TEMP/sealed" && sha256sum --check ./*.sha256)
# Never inherit the production connection during the test restore.
docker exec -i "$PG_CONTAINER" pg_restore -U postgres -d rehearsal --no-acl --no-owner \
  --single-transaction --exit-on-error < "$work/pre-release.dump" 2>"$work/restore.log" || {
  echo "::error::Rehearsal restore failed. No migrations were started."
  exit 1
}
echo "Restored a full database backup in isolation."
