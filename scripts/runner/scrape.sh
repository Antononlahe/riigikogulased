#!/bin/bash
# Called in apps/scraper after the pinned dependency sync.
set -euo pipefail

scrape() {
  printf '::group::Scraper %s\n' "$1"
  uv run --frozen --extra nlp parteidistsipliin-scraper "$@"
  echo "::endgroup::"
}

case "${SCRAPER_COMMAND:-daily}" in
  status)
    if [[ "${HAS_RECIPIENT:-false}" != true ]]; then test -s ../../scripts/backup-recipient.asc; fi
    exec uv run --frozen parteidistsipliin-scraper status
    ;;
  daily)
    scrape daily
    scrape members
    scrape speeches
    scrape verbatims
    scrape election --refresh
    if [[ "$(date -u +%u)" != 7 ]]; then exit 0; fi
    ;;
  activate-term\ *)
    scrape election --refresh
    read -r -a args <<< "$SCRAPER_COMMAND"
    scrape "${args[@]}"
    ;;
  *)
    # Keep manual backfills as arguments. Never evaluate an operator's input.
    read -r -a args <<< "$SCRAPER_COMMAND"
    scrape "${args[@]}"
    exit 0
    ;;
esac

# Weekly enrichment and activation use the same commands.
scrape photos --files-only
for source in erakond profiles eurovoc; do
  scrape "$source" --refresh
done
scrape signatures
