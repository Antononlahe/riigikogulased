# Operating the 2027 Riigikogu transition

The parliamentary dashboard stays on XV until an operator verifies the declaration and activates XVI. Use `/?term=15` for the permanent archive and `/en/?term=15` for English. The same parameter works on a member, search, expense or statistics page. The election directory lives at `/valimised` and `/en/valimised`. Append `?year=2023` for the previous election.

## Releasing a change

Coolify watches `main`. Push a tested commit to `release` to run the [release workflow](../.github/workflows/release.yml). A direct merge or push to `main` bypasses the database checks. Limit who can update both branches in the repository settings. Keep the Coolify build context set to `/apps/web` and supply `DATABASE_URL` at runtime. The app uses a direct PostgreSQL connection with two bounded pools of up to five connections each. Poolers that discard startup options are incompatible.

From a clean checkout based on the latest main, use the following commands. The first push runs the optional rehearsal. The second requests a production release.

```bash
git fetch origin
git merge-base --is-ancestor origin/main HEAD
git push origin HEAD:release-preview
# Check the rehearsal results in Actions.
git push origin HEAD:release
```

1. Both branches run CI, including a fresh replay into PostgreSQL 18. The database job runs after both test suites succeed. It shares a concurrency group with the daily scraper.
2. The runner exports a compressed database dump, encrypts it, verifies the checksum and restores the same dump into isolated PostgreSQL 18. Only encrypted files and checksums are uploaded. An unsuccessful upload or restore stops the job. The runner deletes the temporary plaintext dump.
3. The rehearsal applies all pending migrations in one transaction on the restored copy. Archive repair runs after schema locks are released. It fills missing XV votes, refreshes the 2023 election and expense records when needed and checks the published data. The preview branch stops here.
4. Only the release branch repeats the upgrade against production. The workflow rechecks the head commit before changes. A failed migration rolls the migration transaction back. A later failure can leave completed migrations in place. Investigate before retrying and keep each migration compatible with the previous reader until the web rollout completes.
5. The promotion job fast-forwards `main`, then verifies the matching web build at `/api/health`, ET and EN pages, member links and an XV speech search. If GitHub blocks promotion because a workflow file changed or branch protection requires review, confirm the database job succeeded and the exact tested commit is still current before an authorized maintainer fast-forwards main. A failed live check requires inspecting Coolify. A health check failure does not roll back a completed database change.

The [private connection setup](../scripts/runner/README.md) uses separate importer and backup roles. Only the production migration step uses the existing `DATABASE_URL` Actions secret. The promotion job needs permission to update main. Confirm the production host, free space and provider backup retention. Allow disk and WAL headroom for the largest indexes. Keep automatic backups enabled. Never run `rebuild` on the live database.

## Scraper monitoring

The daily job runs at 05:23 UTC and catches up from its stored progress. It revisits three days of votes and fourteen days of transcripts. On the first day of each month it rechecks the previous year of transcripts for late edits. A twice-monthly workflow renews schedules via GitHub's API. It preserves manually disabled workflows. If all schedules lapse, re-enable them in Actions. Check the latest successful run even when a workflow is active.

Run the **Scheduled scrape** workflow with `status` for a read-only report. Use `daily` to catch up from a missed schedule. Use `repair-transcripts` for historical gaps. This replays the committed transcript archive, skips already indexed entries and recalculates signatures if it adds speeches. Use an explicit backfill for older vote gaps outside the committed archive. A parliamentary recess may have no votes. Check the successful import dates as well as the latest published entries.

The transcript feed can return the same sitting as `https://stenogrammid.riigikogu.ee/202612071500` or `https://stenogrammid.riigikogu.ee/et/202612071500`. Only these timestamp routes share an identity. The importer keeps the original speech keys, checks both URLs when reconciling and rejects a response that contains both for one sitting. If an earlier importer counted both versions, run `verbatims --from YYYY-MM-DD --to YYYY-MM-DD` on a fresh copy first. Check all accepted keys and texts against the official feed. Replay the range again and verify zero further changes. After confirming a backup, repeat the verified import on production. Superseded rows remain available for audit.

The parliamentary API edits transcripts after first publication. A fresh indexed import can retire old speech keys for a completed day within the same sitting, date and term. It keeps earlier rows for audit. Public counts and searches use the accepted version. The importer checks both ends of the previous time range, requires at least 95% of the earlier times in the full speech feed and 90% among indexed MP entries. For a corrected timestamp, only an unambiguous entry for the same member within 30 seconds with at least 70% similarity across the first 160 characters can replace a missing time in the coverage check. Each replacement time can be used once. These checks detect substantial truncation. An incomplete revision stops the transaction. Review the official transcript and retry the affected range with `verbatims --from YYYY-MM-DD --to YYYY-MM-DD`. The current day remains provisional. Cached replays and no-lemma imports cannot retire entries.

## Manual maintenance and diagnostics

For a separately selected database, the following commands are available for audits, incident recovery and initial setup.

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

Migration 0028 removes only the verified duplicate, with a two-second lock wait. On a busy installation an operator can first remove the verified extra copy using `DROP INDEX CONCURRENTLY public.member_speeches_text_trgm_idx` in autocommit. Migration 0029 adds term and ballot history and refreshes the alignment cache. Migration 0030 introduces releases, candidacies and the 100-day review. Migration 0031 builds a new expression index before retiring the legacy FTS index and applies service dates to transcript searches and the 100-day comparison. Migration 0032 adds a flag for superseded transcript versions and filters public views. The migrations take locks. Allow space for both FTS indexes, the ballot update, temporary files and WAL. Review [the measurements](storage.md) before compacting legacy rows.

## Backup and recovery

- The default recipient is [the public OpenPGP key](../scripts/backup-recipient.asc). To rotate it, set the repository variable `ARCHIVE_PUBLIC_KEY` to another full ASCII-armoured public key. Retain the old recovery key for older backups. Keep the corresponding private key offline. Use the dedicated backup login for dumps. Verify that it can read every object and keep the SSH host key pinned. The production database stays on the private Docker network.
- Scheduled backups stream a compressed custom-format dump through GnuPG. Only ciphertext and its checksum are uploaded. Database artifacts expire after 14 days. The source job stores changed cache files and thumbnails against a base commit for 30 days. Missing or invalid recipient material fails the backup. Test the backup manually, retain the provider's automated backups and copy important encrypted releases to long-term storage before expiry. Public repository artifacts are accessible to others. Never upload unencrypted files.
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

The online check compares the official voting list with archived and stored UUIDs, terms and session links. Speech verification compares archived and stored speech keys, dates, speaker IDs and SHA-256 digests of the full text. Independently check the official sitting list and transcript coverage. Reconcile unmatched expense names, vote totals and historical substitutions manually before certifying a baseline. Annual 2027 expenses remain outside term rankings until period-level figures are available. The archive uses the corrected attendance denominator for members and factions. Both exclude roll calls and agenda approval. A neutral ballot counts as present.

The [December XV baseline](corrections.md) records the verified snapshot. Refresh members after repairing votes to import service history for newly discovered MPs. The official roster provides current start dates. The first snapshot where someone is missing can only approximate a departure until the parliamentary record confirms the end date. Verify later changes against individual membership histories. Service intervals include the start date and exclude the end date. Records for people with ballot evidence but no dated service information remain provisional. Review them before signing off.

Store a private dated copy of `reconcile.sql` output, the dump, the raw source archive, Git revision and SHA-256 checksums. Preserve a new version for every correction. Record the date, term, affected source IDs, reason, official evidence and before/after totals in the [correction log](corrections.md). Scraping retries three days of votes and fourteen days of transcripts from the last successful date. The first run after migration can resume from the latest stored event. A successful empty range can advance a watermark. Use explicit backfills for older gaps.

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
