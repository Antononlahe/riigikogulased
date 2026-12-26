#!/usr/bin/env bash
# The private endpoint is on the Linux runner's loopback interface. The
# PostgreSQL service used for rehearsals has its own, separate loopback.
set -euo pipefail
: "${DATABASE_URL:?No dump connection configured}"
exec docker run --rm --network host --read-only --cap-drop ALL \
    --security-opt no-new-privileges --user postgres \
    -e DATABASE_URL -e PGPASSWORD -e PGCONNECT_TIMEOUT=20 \
    --entrypoint sh postgres:18 -ec \
    'exec pg_dump --format=custom --lock-wait-timeout=5s --dbname="$DATABASE_URL"'
