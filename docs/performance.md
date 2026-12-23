# Web performance and low-memory publishing

Local comparison against `e5c1260` using the public XV archive. The current service remains Next.js and PostgreSQL. Build outside the serving host when possible. The [frozen publication experiment](../experiments/frozen-xv/README.md) is a separate prototype.

## Results

The replay used PostgreSQL 18, one logical CPU shared with the web process, 128 MiB of shared buffers and 4 MiB work memory. It had 73,567 speeches including 62,642 stored vectors and 10,925 reconstructed vectors. This was an artificial mix on a disposable replay, with the oldest speeches assigned to the legacy format.

| Local workload | Baseline | Updated |
| --- | ---: | ---: |
| 16 member profiles, median | 680 ms | 131 ms |
| 14 search and browse calls, median | 850 ms | 306 ms |
| 30 requests from three clients, median | 1,755 ms | 394 ms |
| 79 requests including cold and warm routes, total | 44.7 s | 13.5 s |
| Database CPU for these requests | 38.3 s | 8.4 s |
| PostgreSQL sampled peak of anonymous and shared memory | 302 MiB | 186 MiB |
| PostgreSQL idle by the same measure | 150 MiB | 150 MiB |
| Web process idle by the same measure | 85.9 MiB | 85.2 MiB |
| Search group temporary data written | 34.7 MiB | 6.7 MiB |

Each column reports the median of three runs. Request medians are the median of the three run medians. These figures describe a local machine. Operating system caching, the live dataset, concurrent refreshes and network traffic all affect results.

## Changes to the current app

- Group each member's speeches by month once, then join with a generated calendar to keep empty months.
- Cache peer averages for the term in the existing five-minute database and SQL namespace. Each result still excludes that profile's member. A refresh can take about five minutes to appear. Queries, contact details and other personal fields are excluded from this cache.
- Separate lemma and raw word-start searches into two indexed scans. Deduplicate matches, apply filters including the party at the time of the speech, count and choose the page, then load full text and generate highlights. Some exact searches showed little change.
- Add a member-first index on `ballot_alignment` in migration 0033. The index occupied about 1.5 MiB. Keep the existing vote-first index.
- Migration 0034 separately fixes the civil date used for party membership. An original UTC restore had 213,126 alignment rows against 213,129 from a Tallinn refresh. The three rows involved one member and did not affect the current discipline score. Explicit Tallinn dates made full row comparisons agree in UTC, Tallinn and New York. The migration refreshes the materialized view and can block reads. Rehearse on a copy and schedule it for a quiet window.

The replay matched all 128 peer averages within 10⁻¹² and all monthly series, including nine empty series and 1,311 zero buckets. Twenty archived search cases compared ordered hits, totals and snippets. Eight synthetic cases checked the XVI transition, superseded speeches, publication, service dates, same-time results and party filters. Across 15 benchmark variants all 1,185 statuses and normalized HTML text or canonical API JSON responses agreed. This does not certify every visual or interactive state.

## Deployment guidance

The local web build peaked around 1.6–1.8 GiB including charged file cache. A constrained build still reached about 1.4 GiB. A prebuilt Linux image eliminates this build step on the serving host. For a future switch, build from the Git source with LF endings and the `apps/web` context. Use the same image for staging and promotion, keep the previous image and verify the release ID. Use the existing read-only runtime database role. Keep `release-preview`, private backups, migration rehearsal, `release` and `scripts/check-site.sh`. Coordinate any image-based deployment change with the current automatic deployment of `main`. See the [release guide](elections-2027.md).

The build, type check, lint, 75 web tests and 130 scraper tests passed locally. With a saved and reloaded candidate image, the site checks passed on the baseline, candidate and rollback. The archive cannot replace a rehearsal on the latest private backup.

Keep the current database buffer setting initially. At 96 MiB of shared buffers the test saved about 34 MiB idle but loaded 55,170 search blocks into the cache versus 16,100 at 128 MiB. At 64 MiB it saved 68 MiB idle and loaded 112,313 blocks. A block can come from the operating system cache. These buffer sizes do not cap total database memory.
