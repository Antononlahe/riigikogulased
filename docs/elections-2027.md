# Operating the 2027 Riigikogu transition

The parliamentary dashboard stays on XV until an operator verifies the declaration and activates XVI. Use `/?term=15` for the permanent archive and `/en/?term=15` for English. The same parameter works on a member, search, expense or statistics page. The election directory lives at `/valimised` and `/en/valimised`. Append `?year=2023` for the previous election.

## Before merging

1. Confirm the production host, PostgreSQL major version, current schema, backup retention and free space. A merge to main triggers a Coolify build. Keep the existing web release pinned during migration. Pause scheduled writers and take a fresh backup. Never run `rebuild` on the live database.
2. Run the [storage audit](../packages/db/storage-audit.sql) with a read-only role. Missing terms or conflicting sessions require repair before migration. Check the names, validity and complete definitions of both trigram indexes. A missing duplicate is fine. If the surviving index has a different name, use that name for any later maintenance.
3. Restore off-host into an isolated PostgreSQL 18 database with `pg_trgm` available. Rehearse the migration and new app there first. Review query latency and peak disk and WAL usage with real data.
4. In a maintenance window, migrate the intended database with current code. Use a direct PostgreSQL connection. Run the 2023 election import, restore gaps and check the totals. Confirm the read-only app role can select the new views and tables. Deploy the matching web app and scraper together. Keep the runtime `DATABASE_URL` in Coolify. A build no longer needs it. The web service uses two bounded pools of at most five connections each with fixed term startup options. A transaction pooler that drops startup options is incompatible.
5. Check ET and EN, a named MP, an expense year, a speech search and both election pages. Resume the daily schedule. Check the timestamps and the encrypted archive artifact after its first run.

From the repository root, with the appropriate connection selected separately for each database, run the following checks.

```bash
psql "$DATABASE_URL" -X -v ON_ERROR_STOP=1 -f packages/db/storage-audit.sql
pnpm db:migrate
cd apps/scraper
uv sync --frozen --extra nlp
uv run --frozen --extra nlp parteidistsipliin-scraper election --election-code RK_2023
uv run --frozen --extra nlp parteidistsipliin-scraper election --election-code RK_2027 --refresh
uv run --frozen --extra nlp parteidistsipliin-scraper members
uv run --frozen --extra nlp parteidistsipliin-scraper kuluhuvitised
psql "$DATABASE_URL" -X -v ON_ERROR_STOP=1 -f ../../packages/db/reconcile.sql
```

Migration 0028 removes only the verified duplicate, with a two-second lock wait. On a busy installation an operator can first remove the verified extra copy using `DROP INDEX CONCURRENTLY public.member_speeches_text_trgm_idx` in autocommit. Migration 0029 adds term and ballot history and refreshes the alignment cache. Migration 0030 introduces releases, candidacies and the 100-day review. Migration 0031 builds a new expression index before retiring the legacy FTS index and applies service dates to transcript searches and the 100-day comparison. The last three migrations take locks. Allow space for both FTS indexes, the ballot update, temporary files and WAL. Review [the measurements](storage.md) before compacting legacy rows.

## Backup and recovery

- Configure the repository variable `ARCHIVE_PUBLIC_KEY` with the full ASCII-armoured public OpenPGP encryption key. Keep the corresponding private key offline. Use the existing `DATABASE_URL` Actions secret for the scraper. The backup role must have access to every object to be dumped. Verify the TLS configuration for the remote connection.
- Scheduled backups stream a compressed custom-format dump through GnuPG. Only ciphertext and its checksum are uploaded. Database artifacts expire after 14 days. The source job stores changed cache files and thumbnails against a base commit for 30 days. Without a recipient there is no upload. The workflow logs a warning on source runs. Test the backup manually, retain the provider's automated backups and copy important encrypted releases to long-term storage before expiry. Public repository artifacts are accessible to others. Never upload unencrypted files.
- Keep the candidate XML, contacts, private roster snapshots and raw source exports out of commits. Each accepted election release uses hashed, gzipped inputs and an atomic manifest. Preserve each election correction with its source time. An empty 2027 report is expected until publication. The election poller retains the last valid release on failure.
- Create a new empty staging database first. Set `RESTORE_DATABASE_URL` only for that database. Verify the archive signature or delivery channel as well as the checksum. These checksums detect accidental corruption. Public-key encryption alone cannot authenticate a sender.

```bash
set -euo pipefail
scripts/seal-backup.sh database /private/backups
scripts/seal-backup.sh sources /private/backups
# In the download directory, select the exact dump, source bundle and corresponding checksums.
sha256sum --check "$DUMP.sha256" "$SOURCES.sha256"
gpg --decrypt "$DUMP" | pg_restore --no-owner --no-acl --exit-on-error --single-transaction --dbname="$RESTORE_DATABASE_URL"
gpg --decrypt "$SOURCES" | tar -xz -C "$CLEAN_CHECKOUT"
(cd "$CLEAN_CHECKOUT" && test "$(git rev-parse HEAD)" = "$(cat BASE_COMMIT)" && sha256sum --check SHA256SUMS)
```

Source deltas from ephemeral runners each start at their recorded base commit. Restore them to separate private working copies, then merge by sitting ID, vote UUID, election manifest and roster date. A later monthly file from another checkout can lack an earlier day's changes. Keep database dumps as the authoritative recovery source. Restoring a dump also restores reviewed identity links and signed-off coverage totals.

## Reconcile XV and close gaps

Work in `apps/scraper`. Set `THROUGH` to the last fully published day in Tallinn and `TRANSCRIPT_END` to the last verified transcript date. The vote archive contains the fields used for replay and omits unused upstream account fields. Decode old JSONL and new monthly gzip with the same reader. Never infer completeness from a date range alone.

```bash
uv run --frozen --extra nlp parteidistsipliin-scraper backfill --from 2023-04-10 --to "$THROUGH"
uv run --frozen --extra nlp parteidistsipliin-scraper members
uv run --frozen --extra nlp parteidistsipliin-scraper kuluhuvitised
uv run --frozen --extra nlp parteidistsipliin-scraper verbatims --from 2023-04-10 --to "$TRANSCRIPT_END"
uv run --frozen --extra nlp parteidistsipliin-scraper signatures
uv run --frozen --extra nlp parteidistsipliin-scraper verify-archive --from 2023-04-10 --to "$THROUGH" --online
uv run --frozen --extra nlp parteidistsipliin-scraper verify-archive --from 2023-04-10 --to "$TRANSCRIPT_END" --speeches
```

The online check compares the official voting list with archived and stored UUIDs, terms and session links. Speech verification compares archived and stored speech keys, dates and speaker IDs. Independently check the official sitting list and transcript coverage. Reconcile unmatched expense names, vote totals and historical substitutions manually before certifying a baseline. Annual 2027 expenses remain outside term rankings until period-level figures are available. The archive uses the corrected attendance denominator for members and factions. Both exclude roll calls and agenda approval. A neutral ballot counts as present.

The [December XV baseline](corrections.md) records the verified snapshot. Refresh members after repairing votes to import service history for newly discovered MPs. The official roster provides current start dates. The first snapshot where someone is missing can only approximate a departure until the parliamentary record confirms the end date. Verify later changes against individual membership histories. Service intervals include the start date and exclude the end date. Records for people with ballot evidence but no dated service information remain provisional. Review them before signing off.

Store a private dated copy of `reconcile.sql` output, the dump, the raw source archive, Git revision and SHA-256 checksums. Preserve a new version for every correction. Record the date, term, affected source IDs, reason, official evidence and before/after totals in the [correction log](corrections.md). Scraping retries a three-day overlap from each last successful date. The first run after migration can resume from the latest stored event. A successful empty range can advance a watermark. Use explicit backfills for older gaps.

## Candidate period and the count

The [official calendar](https://www.valimised.ee/et/riigikogu-2027/valimistoimingud-ja-tahtajad-riigikogu-valimine-2027) uses Tallinn time.

- Nominations close on 21 January at 18:00. Registration is due by 26 January. Allow three days from actual registration for withdrawals. Recheck corrections at the [official feed](https://opendata.valimised.ee/api/RK_2027/).
- Verify the 12 districts, registration numbers, independent candidates, pending results and electoral list names. A list can differ from a member's party or faction. Only a unique normalised full name plus date of birth or an explicitly reviewed link associates a candidate with a parliamentary UUID. Keep ambiguous candidates unlinked. For a documented alias insert the election code, official application ID and parliamentary UUID into `candidate_links` and rerun `election --refresh`. Use a registration number within an election for records awaiting an application ID.
- Advance and online voting run from 1 to 6 March. Polls close at 20:00 on 7 March. The second count is on 8 March. Actions polls every ten minutes from 17:00 UTC on 7 March and every fifteen minutes on 8 March UTC. These are best-effort schedules. Check workflow failures, station totals, online-vote status, votes and seat totals. The web snapshot cache refreshes after 30 seconds. Clients never poll the provider.
- A final count alone cannot switch the dashboard. Resolve any regressions, missing or malformed releases with the provider before resuming imports. A failed poll is visible on the public page. Use the last verified source and database backup if a bad change was accepted.

## Official declaration and follow-up

Use the real declaration date under [Constitution §61](https://pohiseadus.ee/sisu/3534) once complaints have been resolved. [§66](https://pohiseadus.ee/sisu/3539) governs the first sitting separately. Save the frozen XV baseline. Verify the announced mandates and the serving roster independently, including replacements. Record the declaration source in the log. From `apps/scraper` run the following commands with the verified ISO date in `DECLARED_ON`.

```bash
uv run --frozen --extra nlp parteidistsipliin-scraper election --refresh
uv run --frozen --extra nlp parteidistsipliin-scraper activate-term --declared-on "$DECLARED_ON"
uv run --frozen --extra nlp parteidistsipliin-scraper erakond --refresh
uv run --frozen --extra nlp parteidistsipliin-scraper profiles --refresh
uv run --frozen --extra nlp parteidistsipliin-scraper photos --files-only
uv run --frozen --extra nlp parteidistsipliin-scraper speeches
uv run --frozen --extra nlp parteidistsipliin-scraper verbatims
```

The manual workflow command `activate-term --declared-on YYYY-MM-DD` runs the same guarded switch with follow-up enrichment. It requires a complete count with 101 elected mandates, 101 distinct active XVI roster entries and valid service dates. If it refuses the switch, keep XV live and investigate. Do not invent a date or pad the roster. A published switch can take a minute plus a cache refresh to appear. Review and deploy the generated thumbnails before running `photos` to record their paths. Check the first sitting's session link, committees and districts. New members should appear immediately with no discipline score until 20 counted votes. Review XV again after the first XVI vote and every roster change.

For the first 100 days, reconcile both windows from each declaration date inclusive to day 101 exclusive. The [coverage report](../packages/db/reconcile.sql) provides vote, ballot and speech counts. After independent reconciliation, insert each verified set into `hundred_day_review(term_number,vote_count,ballot_count,speech_count)`. The comparison stays hidden if either window is incomplete, a sign-off is missing or any reviewed count changes. Revoke the affected sign-off for corrections that preserve the counts.

## Recovery from a failed release

Pause writers. If activation or ingestion aborts inside a transaction, verify the last accepted release and active term before retrying. The archive link remains available. If validation after a committed migration or switch fails, retain the failed database for diagnosis, restore the pre-change backup into a fresh database and reconcile it. Switch both applications to the restored database with the matching code version. Replay verified deltas and recheck XV totals before resuming. Keep the previous database until the replacement passes checks. Avoid dropping speech fields or reversing the migration by hand.
