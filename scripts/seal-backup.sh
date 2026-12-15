#!/usr/bin/env bash
# Run from the repository root. Only ciphertext and its checksum leave the runner.
set -euo pipefail
umask 077
: "${ARCHIVE_PUBLIC_KEY:?Set ARCHIVE_PUBLIC_KEY to the backup recipient public key}"
kind=${1:?Use database or sources}
out=${2:?Choose an output directory}
mkdir -p "$out"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export GNUPGHOME="$work"
printf '%s\n' "$ARCHIVE_PUBLIC_KEY" > "$work/recipient.asc"
encrypt() {
  gpg --batch --no-options --compress-algo none --encrypt --recipient-file "$work/recipient.asc"
}

case "$kind" in
  sources)
    # This is a delta against the checked-out commit. Include ignored, private
    # snapshots but never .env files, credentials or other application folders.
    git rev-parse HEAD > "$work/BASE_COMMIT"
    paths=(apps/scraper/cache apps/web/public/members)
    { git ls-files --modified -z -- "${paths[@]}"
      git ls-files --others -z -- "${paths[@]}"
    } | sort -zu > "$work/changes"
    while IFS= read -r -d '' path; do
      if [[ -f "$path" && ! -L "$path" && "${path##*/}" != .* ]]; then
        printf '%s\0' "$path"
      fi
    done < "$work/changes" > "$work/files"
    [[ -s "$work/files" ]] || { echo "No archive changes"; exit 0; }
    xargs -0 sha256sum -- < "$work/files" > "$work/SHA256SUMS"
    tar -czf - --null -T "$work/files" -C "$work" BASE_COMMIT SHA256SUMS | encrypt > "$work/sealed"
    ;;
  database)
    : "${DATABASE_URL:?DATABASE_URL is required}"
    if [[ "${PGDUMP_DOCKER:-}" == 1 ]]; then
      docker run --rm -e DATABASE_URL postgres:18 sh -c 'pg_dump --format=custom --dbname="$DATABASE_URL"' | encrypt > "$work/sealed"
    else
      pg_dump --format=custom --dbname="$DATABASE_URL" | encrypt > "$work/sealed"
    fi
    ;;
  *) echo "Use database or sources" >&2; exit 2 ;;
esac
test -s "$work/sealed"
name="$kind-$(date -u +%Y%m%dT%H%M%SZ).gpg"
mv "$work/sealed" "$out/$name"
(cd "$out" && sha256sum -- "$name" > "$name.sha256")
