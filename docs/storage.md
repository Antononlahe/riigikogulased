# Speech storage and search

The 15 December 2026 rehearsal used disposable PostgreSQL 18.7 databases with 63,558 speeches from the original transcript sample. The source strings were lemmatised with the locked EstNLTK environment. Both layouts include the speech table, TOAST, primary key, unique speech key, member index, positional full-text index and applicable trigram indexes. The original layout was rebuilt with the same text and positional vectors. The compact layout was measured after a concurrent reindex.

| Layout | MiB |
| --- | ---: |
| Stored vectors and two raw text trigram indexes | 297.55 |
| Compact rows and one trigram index, before reindexing | 224.63 |
| Compact rows and one trigram index, after reindexing | 198.69 |

This saved 98.86 MiB, or 33.2% of these speech relations in this trial. One rebuilt legacy trigram index occupied 55.52 MiB. The comparison does not predict production bloat or total database size. Check the serving database with [storage-audit.sql](../packages/db/storage-audit.sql). On-disk archive compression is separate.

All 63,558 reconstructed vectors agreed. Both layouts counted 8,741,254 positions. Ordered result IDs matched for six raw searches and six full-text queries.

| Full-text query | Hits |
| --- | ---: |
| kool | 1,607 |
| riigieelarve | 2,918 |
| "eesti keel" | 901 |
| õpetaja -kool | 906 |
| jääkaru | 3 |
| ema OR isa | 748 |

Reconstructing positions costs CPU. A single phrase-search trial took about 0.69 s versus 0.06 s with stored vectors. A full position scan took about 31 s versus 2.4 s during concurrent work. These are single-run observations. Recheck latency on the target hardware under normal load. The scraper now calculates both signature scopes together. In the repeated local run it produced identical rankings and rewrote zero of 2,725 rows.

## Recovered XV archive

The subsequent full [15 December snapshot](corrections.md) had 73,451 indexed transcript entries after checking service dates, 2,532 votes, 221,259 ballots and 335 expense records. Rebuilding the single trigram index concurrently reduced speech storage from 251.50 to 226.84 MiB. The whole disposable database measured 273.99 MiB afterwards. This run used the expanded archive and a different set of speeches. Use the matched sample above to compare storage formats.

## Source archive

The original 598 votes and 788 uncompressed legislative drafts occupied 53,194,913 bytes in the working tree. The 2,532 recovered votes and the same 788 drafts occupy 5,426,962 bytes, a reduction of 89.8%. Drafts round-trip to the original JSON. The vote archive keeps all fields used by the importer and omits unrelated account fields and embedded API links. The 38 compressed vote files are partitioned by month. The 53 additional transcript files occupy another 3,932,940 bytes. Git history retains older objects.

## Applying the compact format

Follow the [backup and migration procedure](elections-2027.md) first. Migration 0031 leaves populated legacy vectors intact. New speeches use a text stream and a single expression GIN. Use `searchable_speeches.search` or `web_speeches.search` in reads. A legacy column alone misses new speeches. A replay without lemmatisation skips a conflicting text change when it would invalidate a stored vector.

From `apps/scraper`, start with a small sample on a restored database.

```bash
uv run --frozen --extra nlp parteidistsipliin-scraper compact-speeches --batch-size 100 --limit 500
psql "$DATABASE_URL" -X -v ON_ERROR_STOP=1 -f ../../packages/db/storage-audit.sql
```

The conversion updates a row only when both the text and the reconstructed vector still match. Inspect retained rows. Resume with `--after` and the last reported ID. Omitting `--limit` processes the remaining legacy rows. Run during quiet periods. Stop if disk space, WAL or query latency becomes a concern. Updating rows can temporarily grow the database. Normal vacuum makes space reusable inside PostgreSQL. Reclaiming filesystem space from a rewritten heap may require a planned dump and restore or table rewrite.

To check search plans on a restored database, compare an exact raw phrase and a lemmatised phrase and sort by the same keys as the website.

```sql
EXPLAIN (ANALYZE, BUFFERS)
SELECT speech_key FROM web_speeches
WHERE search @@ websearch_to_tsquery('simple', '"eesti keel"')
ORDER BY spoken_at DESC NULLS LAST, speech_key;

EXPLAIN (ANALYZE, BUFFERS)
SELECT speech_key FROM web_speeches WHERE text ~* '\meesti keel\M'
ORDER BY spoken_at DESC NULLS LAST, speech_key;
```

If the audit and restored-copy benchmark justify the extra disk and WAL, rebuild the surviving bloated index outside the migration runner in a standalone autocommit session, for example `REINDEX INDEX CONCURRENTLY public.member_speeches_trgm_idx`. Verify its actual name first. Repeat the audit. Retain the trigram and full-text access paths. Neither stripping positions nor dropping the alignment cache is part of the rollout.
