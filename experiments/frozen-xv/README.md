# Frozen XV web experiment

This is a local capacity test for the published XV Riigikogu. The real web service still uses Next.js. The experiment keeps the same UI, renders both languages once on a build machine and serves files with a Go process. Speech browsing and search still query PostgreSQL. There is no need to ship the speech database to each visitor.

## Results from the archive replay

The archive had 73,567 speeches and 128 member pages per language. The renderer produced 290 HTML documents, including year-specific election pages, and 155 assets. The snapshot occupied 61.7 MiB with the precompressed files.

| Local test | Observation |
| --- | --- |
| Same Chromium workflow on desktop and mobile | The web container peaked at 91.2 MiB with Next.js and 4.5 MiB with the initial Go prototype. Requests to PostgreSQL fell from 55 to 8. This test used warm files and excluded the database. |
| Web limited to 16 MiB and PostgreSQL to 48 MiB, swap disabled | Ordinary search timed out twice on the first cold 478-request batch. A warm test had hidden the cost of reading speech bodies. |
| Same limits with the frozen index | Three cold batches with eight clients each finished in 4.9–8.4 seconds. All 290 documents, 155 assets and 33 API replies matched in each batch. No container was killed. Median database reads per cold batch fell from about 6.6 GiB in the failed test to 232 MiB. |
| Position and lemma verification | 43 terms and pairs in both modes produced the same complete ordered ID lists as the reference predicate, including 594,219 result occurrences. The API comparisons also checked totals, order and highlighted snippets. |

These measurements used one shared logical CPU under Docker on Linux, a separate local PostgreSQL 18 instance, no production data and an unchanged snapshot. The cold runs restarted the database and requested eviction of the disposable volume's clean cached pages and the copied site files. Timings depend on the machine. Docker, the proxy, browser, original writer, builds and the initial restore are outside the 64 MiB **serving** test. Do not copy these caps to the production writer. No production rollout was tested.

## Reproducing the experiment

Use a disposable checkout, a **private local network** and an isolated PostgreSQL 18 replay of the committed XV archive including the transcript index. Use the migrations through 0034. Check that XV is published and selected. Keep the data frozen for the whole experiment. The scripts create the `pilot` schema and must run on a copy. A fresh copy is required for a changed snapshot.

1. In the disposable checkout apply `git apply experiments/frozen-xv/static-only.diff`. This changes in-app navigation to normal document loads. Build the renderer with `docker build -t rk-render apps/web`. Run it against the replay as an existing read-only web role, publish only `127.0.0.1:18082:3000`, and name it `rk-render`.
2. In this directory, use the local replay's psql session to run `postings/build.sql`, `postings/positions.sql` and `postings/browse-index.sql` in order with `ON_ERROR_STOP=1`. Grant the read-only role usage of `pilot` and select on its four tables. No web role needs to write to the index. Build with enough memory outside the serving limits.
3. Set the local session to term 15. Use `psql -XAtq -v ON_ERROR_STOP=1 -f routes.sql > routes.json` against the replay. Run `python3 capture.py rk-render site` with Python 3.11+ and Docker on Linux. It reads a loopback-only renderer and refuses to replace an existing capture. Stop the renderer once the capture is verified.
4. Build the Go service with `docker build -t rk-frozen .`. Its build runs Go tests and vet. Set `DATABASE_URL` privately to a local read-only connection with startup options `rk.term=15` and `timezone=Europe/Tallinn`. Attach it to the same Docker network as the replay. An example in a Linux shell follows.

```sh
docker run --rm --name rk-frozen --network rk-local \
  -e DATABASE_URL -e RK_FROZEN_INDEX=xv -e GOMEMLIMIT=8MiB \
  --memory=16m --memory-swap=16m --read-only --cap-drop=ALL \
  -v "$PWD/site:/site:ro" -p 127.0.0.1:18083:8080 rk-frozen
```

5. Verify `/api/health` and compare `/api/speeches?q=kool`, exact and inflected forms, party filters, member browse, paging and `Eesti keel` against the same snapshot. Check `/`, `/en`, both member directories and `/valimised?year=2023`. For a database cap experiment use a separate restored read-only copy. The trial used 8 MiB shared buffers, 1 MiB work memory, 12 connections, no query parallelism, JIT off and a three-connection Go pool. Test the first request after a cold start.

## How it works and where it stops

The four tables total about 125 MiB on the test database. They store the publication order and dated party, lemma matches, word positions and data for sorting a member's speeches. Each position encodes both document number and token position. A single ordinary space between two words makes them adjacent. Punctuation or extra spaces leave gaps. For a simple query, PostgreSQL can intersect the lists first and load the original text only for the result page. Advanced queries still take the original SQL path. One punctuation-heavy example read about 177 MiB on its own.

This is a single, frozen term. Never attach the index to a changing writer. The site needs a publisher that switches the HTML, assets, matching index and database revision together, retains the previous bundle for rollback and rejects stale versions. Check XV and XVI publication controls, 2027 elections, live refresh, old links, metadata and social cards, error handling, tied sort values, API compatibility and concurrent traffic before considering a rollout. Keep the existing backup and release gates. This directory has no automatic deployment hook.
