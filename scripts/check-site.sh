#!/usr/bin/env bash
set -euo pipefail
base=${SITE_URL:-https://riigikogulased.zatkin.ee}
expected=$(cd apps/web && node scripts/release-id.mjs)
fetch() {
  curl -fsS --max-time 15 --retry 1 "$base$1"
}
for _ in {1..48}; do
  if fetch /api/health | jq -e --arg id "$expected" '.ok and .release==$id' >/dev/null; then
    for route in / /saadikud /en/saadikud /valimised /en/valimised; do
      html=$(fetch "$route")
      [[ "$html" == *'<main'* && "$html" != *'id="__next_error__"'* ]]
      if [[ "$route" == */saadikud ]]; then [[ "$html" == *'/saadik/'* ]]; fi
    done
    fetch '/api/speeches?q=kool&term=15&limit=1' | jq -e '.total > 0' >/dev/null
    echo "Verified release $expected including member records, election pages and speech search."
    exit 0
  fi
  sleep 15
done
echo "::error::The expected web build did not become healthy. Check Coolify before retrying."
exit 1
